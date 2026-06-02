# Security Policy

## Supported Versions

This project is an example production-oriented queue system. Security fixes should target the
latest `main` branch unless release branches are introduced later.

## Reporting Vulnerabilities

Do not open a public issue for suspected secrets, authentication bypasses, or data exposure.
Report privately to the repository owner with:

- affected component
- reproduction steps
- expected versus actual behavior
- suggested fix, if known

## Production Notes

- Do not deploy with local HS256 development tokens.
- Set `ENVIRONMENT=production` and configure OIDC issuer/audience values.
- Store secrets in the hosting provider or secret manager, never in Git.
- Restrict CORS and trusted hosts to deployed domains.
- Use HTTPS for all public traffic.
- Use managed PostgreSQL and Redis with private networking where possible.
