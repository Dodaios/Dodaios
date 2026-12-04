# Contributing

Thanks for helping. Small, focused pull requests are easiest to review.

1. For a bug or task, open an [issue](https://github.com/Dodaios/Dodaios/issues/new/choose).
   For a larger idea, start a [discussion](https://github.com/Dodaios/Dodaios/discussions) first.
2. Fork the repository and branch from `main`.
3. Make the change and add a test when you change behaviour.
4. Run the tests for the part you touched:
   - Python: `pytest tests/unit`
   - Frontend: `cd dodaios/ui/web/frontend && npm install && npm run test`
5. Open a pull request and fill in the template. Show a screenshot when the interface changes.

Code, comments, commit messages and docs are written in English.

## Licensing & Developer Certificate of Origin (DCO)

- **Inbound = Outbound (Apache License 2.0, Section 5):** Unless you explicitly state
  otherwise, any contribution intentionally submitted for inclusion in Dodaios is
  licensed under the [Apache License, Version 2.0](../LICENSE), without any additional
  terms or conditions. If your pull request includes third-party code or assets under a
  compatible separate license, identify them clearly and include their license text and
  notices.
- **Right to contribute (DCO):** By submitting a pull request, you certify in accordance
  with the [Developer Certificate of Origin (DCO 1.1)](https://developercertificate.org/)
  that you created the contribution yourself (or have the legal right to submit it under
  the Apache License 2.0), including any AI-assisted code that you have reviewed and take
  responsibility for.

## Contributor credits

Authors of merged pull requests are automatically credited by their public GitHub
username and avatar in the `README.md` contributors section. If you prefer not to be
listed (or want an existing entry removed), email `contact@dodaios.ai` or mention it in
your pull request.

## Security

Security problems go through the [security policy](SECURITY.md) (`security@dodaios.ai`
or GitHub private vulnerability reporting), not a public issue.
