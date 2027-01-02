# UX flows

## US-01 — Enroll and manage voices

```mermaid
flowchart TD
  A[Settings voice profiles] --> B[Read consent and record samples]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Confirm encrypted profile]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
  G[Speaker says erase my voice] --> H{Turn matched to a profile?}
  H -->|Yes| I[Erase that voiceprint, memory stays for the owner]
  H -->|No| J[Erase nothing, say it was not recognized]
  K[Owner opens memory view] --> L[Filter by speaker and delete rows]
```

AC mapping: AC-01, AC-02, AC-03. Screens: SCR-01, SCR-09.

## US-02 — Recognize the current speaker

```mermaid
flowchart TD
  A[Start voice turn] --> B[Resolve current speaker]
  B --> C{Valid and authorized?}
  C -->|Matched| D[Use that speaker's memory only]
  C -->|Unknown, ambiguous or unavailable| E[Answer with no personal memory]
  D --> F[Stop, cancel or revoke remains available]
  E --> F
```

AC mapping: AC-04, AC-05, AC-06, AC-07. Screen: SCR-02.

## US-03 — Operate the desktop incrementally

```mermaid
flowchart TD
  A[Enable desktop Pilot] --> B[Submit request]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Observe then execute and verify]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-08, AC-09, AC-10, AC-11. Screen: SCR-03.

## US-04 — Keep control of Pilot

```mermaid
flowchart TD
  A[Observe active Pilot] --> B[Review current action]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Approve exact operation or stop]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-12, AC-13, AC-14. Screen: SCR-04.

## US-05 — Pair a native Android companion

```mermaid
flowchart TD
  A[Pair native phone] --> B[Choose scoped grant and scan QR]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Show connected device and scopes]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-15, AC-16, AC-17. Screen: SCR-05.

## US-06 — Use native phone commands

```mermaid
flowchart TD
  A[Open native companion] --> B[Speak or enter command]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Show verified native result]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-18, AC-19. Screen: SCR-06.

## US-07 — Use Android Pilot

```mermaid
flowchart TD
  A[Enable Android Pilot] --> B[Grant OS accessibility and start foreground session]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Execute one fresh node action and verify]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-20, AC-21, AC-22, AC-23. Screen: SCR-07.

## US-08 — Recover and operate safely

```mermaid
flowchart TD
  A[Review status and recovery] --> B[Inspect receipt and status]
  B --> C{Valid and authorized?}
  C -->|Yes| D[Show verified or uncertain outcome]
  C -->|No| E[Show explicit reason and safe recovery]
  D --> F[Stop, cancel or revoke remains available]
```

AC mapping: AC-24, AC-25, AC-26. Screen: SCR-08.
