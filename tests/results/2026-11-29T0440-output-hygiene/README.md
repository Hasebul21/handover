# Output hygiene

Run ID `2026-11-29T0440-output-hygiene`. Saved on November 29, 2026, Asia/Dhaka. The header is in `header.json`.

| File | What it holds |
|---|---|
| `pytest-red.txt` | `tests/test_output_hygiene.py` before any code existed: the module it tests could not be imported, so the file did not collect. |
| `pytest-full.txt` | The whole suite after the change, with `pytest-exit.txt` holding its exit code. |
| `ruff.txt` | `uv run ruff check .` after the change. |

## What the tests check

- **The text check.** A link (a scheme with `://`, `www.`, `javascript:`, a `data:` URL, `mailto:` or a `//host`), a Markdown image, an HTML tag and a control character are each found. Plain words with `<`, `&`, quotes, brackets and Bangla letters are not.
- **Strip or reject.** A control character, a zero-width character and a direction mark are stripped and the words stay. A link, an image or a tag makes the value unusable, because stripping it would leave a value the sender never wrote.
- **Extraction.** A rejected value becomes null and its path is returned, so the handler treats the field as not given. The control record `text_hygiene` names the path and the kind of problem and never holds the text (the test greps the record for the planted words). A tag the sender wrote is already removed from the sender's text before grounding, so a model value that carries one has no source and the request escalates.
- **A personal field, end to end.** An address with a link, an image or markup is held with the generic notice and never written, while a valid mobile number in the same email is written. An address with a control character is written without it.
- **Reply, outbox, case file, report files.** A slot with a link, an image or markup cannot be rendered and falls back to the plain reply. The outbox writer, the case store and the report writer each refuse such text, and a refused notice or case leaves no file.
- **Portal page.** The page files hold no `x-html`, `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(` or `javascript:`. Every bound link is a page anchor or a report download path. No script or image comes from another host. The Alpine.js library file under `vendor/` is not a page file, so it is not read.
- **README.** The "Output channels" section lists the mailbox reply, chat reply, portal page, trace, report and case file, each with how text leaves and what is checked.

## Choices

- No new rule ID was added. The hygiene record cites PRIV-02, and a held personal field cites INFO-05.
- The trace needed no new check: free text is already stored as a length and a hash (decision 12), and the new record holds paths and kinds only.
