# Decision sequences

## Pair and notify — AC-01, AC-02, AC-03, AC-10, AC-12, AC-13, AC-14

```mermaid
sequenceDiagram
    actor Owner
    participant Desktop
    participant API
    participant Phone
    participant Push
    Owner->>Desktop: Select existing conversations and pair
    Desktop->>API: Create bound one-time code
    Phone->>API: Redeem over HTTPS
    API-->>Phone: Restricted cookie and grant summary
    API->>Push: Generic attention, authorized device only
    Push-->>Phone: Notification
    Phone->>API: Refresh authorized pending decisions
    API-->>Phone: Current state or revoked/expired/unavailable
```

## Submit and race — AC-04 through AC-11, AC-14

```mermaid
sequenceDiagram
    participant Phone
    participant Desktop
    participant Coordinator
    participant Ledger
    participant Runtime
    Phone->>Coordinator: Operation ID, revision, schema-bound response
    Coordinator->>Coordinator: Recheck grant, pending state and once-capability
    Coordinator->>Ledger: Reserve decision + receipt + dispatch intent
    Desktop->>Coordinator: Concurrent response to same decision
    Coordinator-->>Desktop: Already accepted; refresh
    Coordinator->>Ledger: Mark dispatching
    Coordinator->>Runtime: Validated bounded continuation
    alt acknowledged
        Runtime-->>Coordinator: Accepted decision
        Coordinator->>Ledger: Record acknowledgement
        Coordinator-->>Phone: Receipt; execution completion is separate
    else crash or lost acknowledgement
        Phone->>Coordinator: Reconcile original operation or pending state
        Coordinator->>Ledger: Recover dispatch as uncertain
        Coordinator-->>Phone: Reconciled result or desktop-required, no blind replay
    end
```

Invalid answers mutate nothing. Stale revisions cannot reuse an earlier preview. Revocation shares the commit boundary, so either acceptance precedes revocation or the submission is denied. A decision already committed is not retrospectively cancelled by device revocation.
