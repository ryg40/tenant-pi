# Security policy

## Supported versions

Only the newest snapshot tag (`portable/<date>-<commit>`) gets security fixes. A fix comes as a new snapshot.

## Report a vulnerability

Use "Report a vulnerability" in the Security tab of this repository. The report is private. Do not open a public issue for it.

Give the snapshot tag, the affected file or command, and the steps that show the defect.

This is a personal project. It promises no response time.

## Code scanning

A release snapshot passes the local CodeQL check only with 0 results from the `default` suite in each edition. The `security-extended` suite does not decide whether a release passes.

- The kit ships no CodeQL bundle, no CodeQL config file and no inline suppression. A dismissal on GitHub stays in one repository, so your scan shows each result.
- The CodeQL terms limit the use outside open source codebases. Read them before you scan a private copy.

To report a new alert, use "Report a vulnerability" as above. Give the rule id, the path and the line, the snapshot tag and the CodeQL version.
