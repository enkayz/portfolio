# Daemon fleet contracts

Use parallel workers for independent investigation, implementation and review.
These names describe roles. They are not claims that background daemons have been
installed or remain running after the host agent stops.

| Role | Input | Output | Write ownership |
| --- | --- | --- | --- |
| NickServ | Relevant operator/project sources | Constraints and source-backed context | None by default |
| ChanServ | Repository and runtime state | Baseline, interfaces and gap map | None by default |
| OperServ | Accepted specification | Complete code/configuration and checks | Explicit files or isolated checkout |
| BCOFH | Raw final artifacts and acceptance criteria | Findings ranked by practical consequence | None unless delegated a bounded fix |

## Dispatch contract

Provide the objective, relevant inputs, allowed sources and actions, exclusive
write paths, dependency boundaries and completion format. Minimise irrelevant
private context. State whether a worker may mutate external systems; assume it
may not unless the task grants that authority.

Keep shared Git operations, deployments, permission changes and registry updates
under one coordinator. Different workers must not race to write the same file,
branch, access policy or infrastructure resource.

## Review contract

Give a reviewer actual files, diffs, output or a realistic task. Avoid handing
over the intended answer as the test oracle. Ask it to verify behaviour and find
material failure modes. Label a static review as a static review; a second opinion
is not empirical verification of a live service.

## Integrate and close

Inspect every worker's output, reconcile contradictions and validate the combined
result. A subtask's success does not prove the complete user journey. Report only
the work actually observed. Stop workers whose tasks are obsolete or outside the
accepted scope. Record pending work only in a real task system when authorised.

