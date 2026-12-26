# Vendored CDN files

Third-party files that `web_client/index.html` loads from a CDN, kept here so the web tests run
offline. They are used only by the tests; the app still loads them from the CDN.

| File | Version | License |
|------|---------|---------|
| `bootstrap.min.css.gz`, `bootstrap.bundle.min.js.gz` | Bootstrap 5.3.3 | MIT (`LICENSE-bootstrap`) |
| `jquery-3.7.1.min.js.gz` | jQuery 3.7.1 | MIT (`LICENSE-jquery`) |

They are gzipped (`gzip -9n`) so the content stays byte-identical to the CDN: `test_harness.py`
checks each one against its SRI hash, and the pre-commit whitespace hooks would alter plain files.
Fonts and icons are not vendored; the tests answer them with an empty stylesheet.

When `index.html` moves to another version, the tests fail with a request that is not mocked.
Replace the file here and update `VENDOR` in `tests/web/support.py`.
