# Security policy

## Report a vulnerability

Do not open a public issue for a vulnerability. Use "Report a vulnerability" in the Security tab of this repository; that report is private.

Give the snapshot tag, the affected file or command, and the steps that show the defect.

This is a personal project. It promises no response time.

## Supported versions

Only the newest snapshot tag (`portable/<date>-<commit>`, or `core/<date>-<commit>` of the core edition) gets security fixes. A fix comes as a new snapshot.

## Code scanning

To report a new alert of a code scan, use "Report a vulnerability" as above. Give the rule id, the path and the line, the snapshot tag and the CodeQL version.

- **Before you scan a private copy:** read the CodeQL terms. They limit the use outside open source codebases.
- **What a release passes:** the local CodeQL check, only with 0 results from the `default` suite in each edition. The `security-extended` suite does not decide whether a release passes.
- **What your own scan shows:** each result. The kit ships no CodeQL bundle, no CodeQL config file and no inline suppression, and a dismissal on GitHub stays in one repository.
