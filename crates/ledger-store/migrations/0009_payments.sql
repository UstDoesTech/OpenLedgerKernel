-- Paying another bank (K-30, D-33). Three things, and nothing that can hold a bank detail or
-- free text:
--
--   * a settlement account kind: the account a payment's value waits in while the rail has it;
--   * payment: one row per payment, with its state and the journals that moved its value. The
--     payee's sort code and account number are never stored here. They go to the rail for the
--     one send and nowhere else;
--   * the calls that post a payment and its return, each one journal written with its record in
--     one call, so a cell never holds half of either.

alter table account drop constraint account_kind_check;
alter table account add constraint account_kind_check
  check (kind in ('customer', 'internal', 'general_ledger', 'settlement'));

alter table api_request drop constraint api_request_kind_check;
alter table api_request add constraint api_request_kind_check
  check (kind in ('account.open', 'transfer', 'payment.send'));

alter domain resource_ref drop constraint resource_ref_check;
alter domain resource_ref add constraint resource_ref_check
  check (value ~ '^(acc|jr|pay)_[a-z0-9]{1,64}$');

create domain payment_ref as text check (value ~ '^pay_[a-z0-9]{1,64}$');

create table payment (
  tenant_id          tenant_ref   not null,
  id                 payment_ref  not null,
  state              text         not null check (state in ('held', 'sent', 'settled', 'returned')),
  payer_account_id   account_ref  not null,
  settlement_account account_ref  not null,
  amount             bigint       not null check (amount > 0),
  currency           currency_code not null,
  journal_id         journal_ref  not null,
  return_journal_id  journal_ref,
  created_at         timestamptz  not null default now(),
  updated_at         timestamptz  not null default now(),
  primary key (tenant_id, id),
  foreign key (tenant_id, payer_account_id) references account (tenant_id, id),
  foreign key (tenant_id, settlement_account) references account (tenant_id, id),
  check ((state = 'returned') = (return_journal_id is not null))
);

-- Makes this cell's settlement account for a currency, and its first epoch, here. Safe to repeat.
-- post_payment calls it, so a caller does not.
create function ensure_settlement_account(
  p_tenant text, p_account text, p_currency text, p_home text
) returns void language plpgsql
  set search_path from current
as $$
begin
  insert into account (tenant_id, id, kind, currency, normal_side, allow_negative)
  values (p_tenant::tenant_ref, p_account::account_ref, 'settlement', p_currency::currency_code, 'credit', false)
  on conflict (tenant_id, id) do nothing;
  insert into epoch_fence (tenant_id, account_id, epoch, home)
  values (p_tenant::tenant_ref, p_account::account_ref, 1, p_home::node_name)
  on conflict do nothing;
end $$;

-- Moves value between two accounts homed at this cell as one journal of the given type, and
-- returns the watermark and whether it was already there. Like post_same_cell, but the journal's
-- type is the caller's. A decline, such as insufficient funds, fails the whole call and writes
-- nothing.
create function post_typed_journal(
  p_tenant text, p_journal text, p_type text, p_actor text,
  p_from text, p_to text, p_amount bigint, p_currency text, p_origin text,
  p_from_epoch bigint, p_to_epoch bigint, p_entry_debit text, p_entry_credit text
) returns table (watermark bigint, replayed boolean)
  language plpgsql
  set search_path from current
as $$
declare
  debit  record;
  credit record;
begin
  insert into journal (tenant_id, id, idempotency_key, type, effective_date, actor)
  values (p_tenant::tenant_ref, p_journal::journal_ref, substr(p_journal, 4), p_type::journal_type, current_date, p_actor::actor_ref)
  on conflict (tenant_id, id) do nothing;
  select * into debit from post_leg(p_tenant, p_journal, p_from, 1::smallint, 'debit', p_amount, p_currency,
                                    p_to, p_origin, p_from_epoch, p_entry_debit);
  select * into credit from post_leg(p_tenant, p_journal, p_to, 2::smallint, 'credit', p_amount, p_currency,
                                     p_from, p_origin, p_to_epoch, p_entry_credit);
  update journal j set state = 'posted'
   where j.tenant_id = p_tenant::tenant_ref and j.id = p_journal::journal_ref and j.state = 'pending';
  insert into settlement (tenant_id, journal_id) values (p_tenant::tenant_ref, p_journal::journal_ref)
  on conflict do nothing;
  return query select credit.watermark, debit.replayed and credit.replayed;
end $$;

-- Takes the payment's value from the payer into the settlement account and records the payment as
-- held, in one call. Safe to repeat: the same payment id writes nothing the second time.
create function post_payment(
  p_tenant text, p_payment text, p_journal text, p_actor text,
  p_payer text, p_settlement text, p_amount bigint, p_currency text, p_origin text,
  p_payer_epoch bigint, p_settlement_epoch bigint, p_entry_debit text, p_entry_credit text
) returns table (watermark bigint, replayed boolean)
  language plpgsql
  set search_path from current
as $$
declare
  posted record;
begin
  -- The settlement account is made inside this call, so a payment that is declined leaves nothing,
  -- not even an empty account.
  perform ensure_settlement_account(p_tenant, p_settlement, p_currency, p_origin);
  select * into posted from post_typed_journal(p_tenant, p_journal, 'payment.send', p_actor, p_payer, p_settlement,
         p_amount, p_currency, p_origin, p_payer_epoch, p_settlement_epoch, p_entry_debit, p_entry_credit);
  insert into payment (tenant_id, id, state, payer_account_id, settlement_account, amount, currency, journal_id)
  values (p_tenant::tenant_ref, p_payment::payment_ref, 'held', p_payer::account_ref, p_settlement::account_ref,
          p_amount, p_currency::currency_code, p_journal::journal_ref)
  on conflict (tenant_id, id) do nothing;
  return query select posted.watermark, posted.replayed;
end $$;

-- Moves a payment along: held to sent, sent to settled. Anything else is refused, so a payment
-- that has settled or come back cannot move again. Asking for the state it is in changes nothing.
create function advance_payment(p_tenant text, p_payment text, p_to text)
returns text language plpgsql
  set search_path from current
as $$
declare
  now_state text;
begin
  select state into now_state from payment
   where tenant_id = p_tenant::tenant_ref and id = p_payment::payment_ref for update;
  if not found then
    raise exception 'unknown payment %', p_payment using errcode = 'LE004';
  end if;
  if now_state = p_to then
    return now_state;
  end if;
  if (now_state, p_to) in (('held', 'sent'), ('sent', 'settled')) then
    update payment set state = p_to, updated_at = now()
     where tenant_id = p_tenant::tenant_ref and id = p_payment::payment_ref;
    return p_to;
  end if;
  raise exception 'a % payment cannot become %', now_state, p_to using errcode = 'LE010';
end $$;

-- Gives a payment's value back to the payer with a new journal that mirrors the first, and marks
-- the payment returned, in one call. The first journal and its entries are not touched. A held or
-- sent payment can return; a settled one cannot. Safe to repeat.
create function return_payment(
  p_tenant text, p_payment text, p_journal text, p_actor text, p_origin text,
  p_payer_epoch bigint, p_settlement_epoch bigint, p_entry_debit text, p_entry_credit text
) returns table (watermark bigint, replayed boolean)
  language plpgsql
  set search_path from current
as $$
declare
  p payment%rowtype;
  posted record;
begin
  select * into p from payment
   where tenant_id = p_tenant::tenant_ref and id = p_payment::payment_ref for update;
  if not found then
    raise exception 'unknown payment %', p_payment using errcode = 'LE004';
  end if;
  if p.state = 'settled' then
    raise exception 'a settled payment cannot be returned' using errcode = 'LE010';
  end if;
  select * into posted from post_typed_journal(p_tenant, p_journal, 'payment.return', p_actor,
         p.settlement_account::text, p.payer_account_id::text, p.amount, p.currency::text, p_origin,
         p_settlement_epoch, p_payer_epoch, p_entry_debit, p_entry_credit);
  update payment set state = 'returned', return_journal_id = p_journal::journal_ref, updated_at = now()
   where tenant_id = p_tenant::tenant_ref and id = p_payment::payment_ref and state <> 'returned';
  return query select posted.watermark, posted.replayed;
end $$;
