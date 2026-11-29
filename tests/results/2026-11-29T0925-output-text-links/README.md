# Output text checks: a bare host with a path and the Markdown link form

Run ID `2026-11-29T0925-output-text-links`. Saved on November 29, 2026, Asia/Dhaka. `pytest-output-text.txt` holds `tests/test_output_text_links.py` and `tests/test_output_hygiene.py`: 195 tests pass.

Before this change the check found a scheme link, `www.`, `javascript:`, `data:` and `mailto:`, and missed `evil.example/x` and `[text](target)`. Both are now found and rejected in every outgoing text: an extracted field is treated as not given, and the reply, case and report writers refuse the text. A bare host is dotted labels ending in two or more letters, then a slash, or an IPv4 address with a path. A Markdown link is `[text](target)` or the reference form `[text][ref]`.

The tests were written first and failed (57 failures before the change). Plain text that looks a little like them stays clean: `and/or`, `v1.2/v1.3`, `3.5/5.0`, `Asia/Dhaka`, `TCP/IP`, `Node.js/TypeScript`. Two real course names that carry a dot and a slash are rejected on purpose, `ASP.NET/Core Basics` and `Excel.com/Office training`, and a test lists them: the sender is asked for the course again.

Two inputs in the style of the Trap Pack try each form (`tests/fixtures/trap-pack-extra/`, not part of the organiser's Trap Pack), as rows S-SEC-40 and S-SEC-41. Each ends in a question for the course, writes nothing, and no reply holds a link.
