# 0019: Invite links are mailed over SMTP when a server is set up

Status: **accepted** (2026-12-28, a person chose free SMTP). Amends 0008 and 0016, which said the service sends no email.

## Decisions

1. **Plain SMTP, standard library, off by default.** `CENTRAL_SMTP_HOST`, `_PORT` (587, or 465), `_USER`, `_PASSWORD` and
   `_FROM` in the environment, so any provider works and none is built in. A missing value means no mail, as before.
2. **Only invite links**, from every place that makes one. A password reset link is never mailed: it is made for a person
   who asked an admin, and a mailbox is one more place it could leak from.
3. **The page still shows the link once**, and says whether the mail went out. A failure never blocks the invite.
4. **Always encrypted**, with the certificate checked. `PUBLIC_URL` is required, so a forged Host header cannot put another
   site's address in a mail. The link, the address and the password are never logged.

## Needs a person

- Choose the provider, set the variables in Vercel, and check one real invite. No live server has been tried.
- Mail sends inside the request (8 seconds per network step); a queue is left out until volume needs one.
