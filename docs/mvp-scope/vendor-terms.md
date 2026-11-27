# Vendor input-data terms (B6)

Recorded 2026-11-23 from OpenAI's own pages. Quotes are short; follow the links for the full text.

## OpenAI

| Item | API key (production: customer keys) | Personal ChatGPT login (Free, Plus, Pro) |
|---|---|---|
| Training | Not used by default: "data sent to the OpenAI API is not used to train or improve OpenAI models" ([your-data](https://developers.openai.com/api/docs/guides/your-data)). Exception: "API content from a limited subset of API customers" may be used for safety classifiers ([data controls FAQ](https://help.openai.com/en/articles/7730893-data-controls-faq)) | On by default: "data sharing is enabled by default". Turn off Settings > Data controls > "Improve the model for everyone". Codex with a personal account follows the same toggle ([data controls FAQ](https://help.openai.com/en/articles/7730893-data-controls-faq)) |
| Retention | "retained for up to 30 days, unless longer retention is required by law" for abuse monitoring. Zero Data Retention: eligible endpoints, "subject to prior approval by OpenAI" ([your-data](https://developers.openai.com/api/docs/guides/your-data); [enterprise privacy](https://openai.com/enterprise-privacy/), updated 2026-01-08) | Consumer privacy policy ([ROW privacy policy](https://openai.com/policies/row-privacy-policy/), updated 2026-02-06) |
| Region | Per API project, for eligible organizations, set at project creation and fixed afterwards: US, EU (EEA + Switzerland) and other listed regions ([data residency](https://developers.openai.com/api/docs/guides/data-residency)) | Not selectable: "processing and storing your Personal Data in our facilities and servers in the United States" ([ROW privacy policy](https://openai.com/policies/row-privacy-policy/)) |

Verdict (owner to confirm): pass for API keys. For the local Codex backup, this machine's Codex signs in with a ChatGPT account (`auth_mode: chatgpt`, checked 2026-11-23), so it passes only with the training toggle off. Turn it off, then set `STAGE2_CODEX_BACKUP=1`.

Not found on openai.com: a page that names the terms for Codex CLI with a ChatGPT sign-in, beyond the training toggle above.

## Google, xAI, Meta
Not read yet (see scope B6).
