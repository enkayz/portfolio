# System 8: start at zero

The visible error is an observation point. Find the first failed dependency in
the actual transaction before choosing an intervention. Layer 0 describes intent,
ownership and operating conditions; it is a diagnostic practice, not a replacement
for networking standards or proof of a physical mechanism.

## Trace the transaction

1. Establish the outcome, owner, authority and acceptance condition.
2. Start at the user's entry point and reproduce the failing transaction.
3. Follow the real path through application, identity, data, transport, network,
   runtime, storage and operational dependencies as applicable.
4. Find the earliest condition that violates the required contract.
5. Change the lowest effective layer within scope.
6. Verify that condition and repeat the original transaction.
7. Update the relevant runbook, configuration or ownership record with verified
   learning.

Do not force every fault into an OSI layer. A missing deployment owner, wrong
account, stale secret reference or unsupported assumption may be the decisive
cause. A source label and a live deployment ID can be more informative than an
application error message.

## Preserve behaviour

Record the baseline and rollback point before consequential changes. Repair the
existing service where practical. Move or replace a service only when its failure
mode, operational cost or compatibility justifies the change and the operator's
scope permits it. Preserve data and working interfaces throughout a transition.

## Evidence at two levels

A corrected configuration proves only its own content. Verify the runtime loaded
it and the intended user can complete the operation. For publication, check the
actual path, response type, expected bytes and client consumption. For SSH, check
the actual authentication mode and target account, not merely network reachability.

