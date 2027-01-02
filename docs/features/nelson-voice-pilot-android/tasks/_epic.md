# Epic — Nelson voice, Pilot and Android

Three implementation streams: Voice T03–T08 and T27, desktop Pilot T09–T14, native Android T15–T24. Shared foundation T01–T02 and final gates T25–T26. Start T03, T04, T09 after T01; T15 after T02. Use isolated worktrees and do not edit shared interfaces in parallel without contract agreement. Each task is intended to be <=1 day and separately reviewable; split if discovery proves larger. Do not mark tasks done until evidence exists.

```mermaid
flowchart TD
  T01 --> T02
  T01 --> T03
  T01 --> T04
  T03 --> T05
  T04 --> T05
  T05 --> T06
  T05 --> T07
  T06 --> T07
  T07 --> T08
  T03 --> T27
  T06 --> T27
  T27 --> T08
  T01 --> T09
  T02 --> T10
  T09 --> T10
  T10 --> T11
  T10 --> T12
  T11 --> T13
  T12 --> T13
  T13 --> T14
  T01 --> T15
  T02 --> T15
  T15 --> T16
  T15 --> T17
  T16 --> T18
  T17 --> T18
  T17 --> T19
  T18 --> T20
  T17 --> T21
  T02 --> T21
  T21 --> T22
  T18 --> T23
  T22 --> T23
  T19 --> T24
  T20 --> T24
  T23 --> T24
  T08 --> T25
  T14 --> T25
  T24 --> T25
  T25 --> T26
```
