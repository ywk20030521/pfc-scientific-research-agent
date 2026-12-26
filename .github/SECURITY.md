# Security Policy

## Supported versions

Security fixes are applied to the latest `1.1.x` release.

## Reporting a vulnerability

Do not open a public issue for vulnerabilities, leaked credentials, unsafe
execution paths, authorization bypasses, or private research data.

Use GitHub's private vulnerability reporting for this repository when available.
If it is unavailable, contact the repository owner through GitHub and provide:

- affected version and host;
- impact and prerequisites;
- minimal reproduction;
- sanitized logs or patch proposal.

## Security boundaries

- PFC execution is local and requires explicit project-boundary authorization.
- Formal runs require a signed, short-lived execution credential bound to the
  decision, model, parameters, run configuration, and context version.
- The gateway must not expose raw Itasca execution tools to the agent.
- Technical PASS, generated files, and UI output do not prove scientific
  validity.

Never include PFC license credentials, API tokens, private project data, or
personal absolute paths in reports.
