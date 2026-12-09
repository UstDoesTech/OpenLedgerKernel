# Tearing down the old Europe estate

The proving environment was first made in the Europe geography (the `europe` geo, whose regions are in `infra/geos.json`), and moved to the UK geography as `uk` (I-01wa). The move made new state under `uk/` and did not touch the old estate. This runbook takes the old estate down.

The code that made it has changed a lot since. So `infra/envs/europe` is a **frozen copy** of the layers as they were just before the move, and `infra/frozen-europe` holds the modules and data files they read, as they were then. Its state keys are the old ones (`europe/<layer>`). It can only be destroyed: `infra-environment` refuses `up` and `list` for it, and nothing in the live tree reads it.

## Before you start

- Check what is there. Its resources carry the tag `ledger_environment=europe` (an AWS default tag, a Google Cloud default label, and a tag on the Azure resource groups). Look at each cloud's console or tag search for that tag. If nothing has it, there is nothing to take down.
- The `infra-apply` environment's secrets must still be the ones the old layers read: `TF_VAR_azure_subscription_id`, `TF_VAR_state_bucket`, `TF_VAR_administrator_ssh_public_key` and the others the layers list in `infra/envs/europe/<layer>/variables.tf`. `TF_VAR_azure_flatcar_image_id` is not needed: the frozen layers give it an empty default, because a destroy does not use it.
- Nothing here is a secret, and none of it needs a change to a secret or a role. The destroy uses the same identities as any other `down`.

## Take it down

1. Run **`infra-environment`** with `env` set to `europe`, `action` set to `down` and `confirm` set to `europe`. A first job lists the layers in reverse order in its summary and needs no approval. Check the list, then approve `infra-apply` when the second job waits. (`up` and `list` with `up` are refused for this environment, on purpose.)
2. For each layer, last first, it plans. A plan that only changes things in place is applied first (the summary says "brought into line first"). If the plan adds something (a thing deleted outside OpenTofu, such as a database already removed), nothing is applied and the summary says the layer was "left as it is". Anything that would replace or delete in the current plan stops it. Then it plans and applies the destroy. Run it again after any stop. Finished layers are skipped before anything is planned, because a destroyed layer's state is empty (the summary says "nothing left to destroy").
3. When it finishes, the read-only `leftovers` job counts what each cloud still holds under `ledger_environment=europe`. It should say nothing is left, apart from the two things it counts apart (AWS keys waiting out their 7 days, and Google Cloud key rings and keys, which Google never deletes).

## If it stops

| It says | What it means |
| --- | --- |
| `Layer <name> does not match its code, so Down stopped` | The plan for that layer replaces or deletes something. Changes in place are applied first, and adds are skipped. Down already applies a plan that only changes things in place (tags, policies, protections) before it destroys the layer, and says so in the summary. Read the plan with `infra-apply` for that layer (it still works for this environment, and shows the plan to a person first), and do not approve one that adds or replaces anything. A protection still on in a layer that was left as it is shows up as a cloud error when the destroy is applied. Then run `down` again. |
| `would destroy or replace something` on a plan that is not a destroy | Same cause. Do not approve a plan that adds or replaces anything. |
| A cloud error naming a missing image or resource | Something was already deleted by hand. Remove it from state with `tofu state rm` by hand, with your own sign-in, then run `down` again. An agent never runs that. |
| Nothing is left in the clouds but the layer will not finish | Check the leftovers job's counts first. Do not delete the state until the clouds are empty. |

## After it

- The state objects under `europe/` in the state bucket stay. Delete them by hand once the leftovers job says nothing is left.
- Then remove the frozen copy: delete `infra/envs/europe` and `infra/frozen-europe`, and the lines in `tests/test_envs.py` and the other tests that allow for it. Ask for that as a task so the plan records it.
