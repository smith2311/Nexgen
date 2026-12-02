# NexGen BCP / IT Disaster Recovery Runbook

- `nexgen-BCP-DR-Runbook-v1.0.docx` — the document. Distribute this.
- `nexgen-BCP-DR-Runbook-v1.0.src.md` — editable source. Change this, then regenerate.
- `nexgen-BCP-DR-Runbook.reference.docx` — Word styles (page setup, footer, table and heading styles).

Regenerate after editing the source:

```bash
pandoc nexgen-BCP-DR-Runbook-v1.0.src.md \
  --reference-doc=nexgen-BCP-DR-Runbook.reference.docx \
  -f markdown+bracketed_spans+pipe_tables \
  --toc --toc-depth=2 --metadata lang=en-GB \
  -o nexgen-BCP-DR-Runbook-v1.0.docx
```

Conventions in the source:

- `[TO BE COMPLETED]{custom-style="Blank"}` renders as a yellow highlighted blank.
- `[DRAFT — ESTIMATE, UNTESTED]{custom-style="DraftNote"}` renders as a red italic marker.
