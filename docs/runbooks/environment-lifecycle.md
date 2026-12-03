# Making an environment, and trashing it

Use this to stand up a new environment in a few dispatches, or to throw one away and make it again. It chains the steps that [First run](first-run.md) lists one at a time. The reasons and settings are in [Credentialed workflows](../credentialed-workflows.md).

Every step here changes a real cloud account, so a person runs it, through its workflow. An agent never does.

## What is done once for the account

Nothing here is repeated for a new environment. If a step is missing, a later run stops and says so.

- The repository's settings, the three GitHub environments and the plan store ([First run](first-run.md), sections 1 to 3).
- Each cloud's trust and roles, and the Azure resource providers registered by hand ([First run](first-run.md), section 4).
- The secrets of the `infra-apply` environment ([First run](first-run.md), section 5), and the `TF_VAR_` secrets that [`infra/envs/README.md`](../../infra/envs/README.md) lists.
- The Entra group that administers the Azure database servers (a person makes it, once, from the commands in [Running the infrastructure](../infrastructure.md)).
- For Google Cloud, the Cloud Asset API switched on in the project, and the `infra-plan` service account allowed to search assets. The check for leftovers needs them.

## What is done for each environment

1. **Mark it.** `infra/envs/<env>/lifecycle.json` lists the layers in order, the steps that are not OpenTofu, and whether the environment is `disposable`. A proving environment is. Only a disposable one can be torn down, and only a disposable one keeps no name for later, which is what lets it be made again at once.
2. **Set the one-off boot steps, if the cells are managed.** Add the repository secrets `TF_VAR_create_database_role` and `TF_VAR_migrate_database`, both `true`, so that the API machine makes its role and schema on its first boot ([Applying the ledger schema](applying-the-ledger-schema.md)).
3. **See the order.** Dispatch **`infra-environment`** on `main` with `action` set to `list`. The summary shows every layer and step. It needs no approval and touches nothing.
4. **Stand it up.** Dispatch **`infra-environment`** with `action` set to `up`, and approve the `infra-apply` environment **once**, after reading the list. It plans each layer, skips a layer with nothing to change, applies the rest, and stops at the first failure.
5. **Carry on after a stop.** It stops in four places. Fix the cause and dispatch it again. Finished layers have nothing to change, so it carries on where it stopped.

   | It says | Do this, then run `up` again |
   | --- | --- |
   | An image is not published yet | Run **`publish-images`** with `image` set to the image it names. If the digest in `infra/images.json` is new, merge the pull request that adds it first. |
   | A layer would destroy or replace something | Read the plan in the plan store. Use **`infra-apply`** for that layer if you mean it. |
   | A layer failed | Read its log in the plan store ([Troubleshooting](troubleshooting.md)). |
   | The session ran out | Nothing to fix. Run it again. |

6. **Check it.** [First entry](first-entry.md) makes the first entry through the API. For the AWS page, see [Putting the AWS API and page on the internet](exposing-the-api-in-aws.md).
7. **Tidy up.** Delete `TF_VAR_create_database_role` once the role exists, so the machine can no longer read the administrator's credential.

## Trashing it

Only a disposable environment can be torn down.

1. Dispatch **`infra-environment`** with `action` set to `list` and `env` set to the environment. Then set `action` to `down` to see the layers in reverse order.
2. Dispatch **`infra-environment`** with `action` set to `down`, `env` set to the environment, and `confirm` set to the same name, typed again. Approve the `infra-apply` environment once.
3. If it stops because a layer "does not match its code", run `up` once, which brings the protections into line, and then run `down` again. If it stops for any other reason, read the log in the plan store and run `down` again.
4. When `down` finishes, the `leftovers` job lists what each cloud still holds under the environment's tag and fails if anything is left. Two things are expected and are counted apart: AWS keys waiting out their 7 days, and Google Cloud key rings and keys, which Google never deletes.

## Checking that nothing is left

Read the summary of the `leftovers` job. It shows counts and cloud names only, and says **Nothing is left in what was checked** when it is clean. A cloud that has no identity set on the environment is reported as not checked. The listings are in the plan store, under the run's id, if you need to see what remains.

Tagged resources only are counted. Azure is checked by its tagged resource groups, and AWS by its tags, which do not cover every kind of resource. After a teardown you will not use again, glance at each cloud's bill for a day or two.
