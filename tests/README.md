# Tests

The test suite is offline. It uses synthetic responses and test doubles, plus Chromium against a local HTTP server for traffic logging. Tests do not access Alsa, buy tickets, or cancel tickets.

```powershell
python -m unittest discover -s tests -t .
```

The suite covers URLs and payloads, parsers, policy, storage, service behavior, agent confirmations, monitoring, traffic redaction, and layer dependencies. Fixtures are synthetic. Do not place original HAR captures in the fixtures directory.
