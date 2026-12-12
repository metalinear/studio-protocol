# Walk through one execution

These sample identifiers are illustrative. The runner generates fresh ones.

## Choose the version

An anonymous GET to `https://backend.example/.well-known/metalinear-studio` returns:

```json
{
  "protocol": "metalinear-studio",
  "versions": [{
    "version": "0.1.0-draft.1",
    "status": "draft",
    "basePath": "/v/draft1",
    "auth": {"method": "bearer-key"},
    "capabilities": []
  }]
}
```

After the user selects this exact draft, send the backend-issued bearer credential to versioned operations at `https://backend.example/v/draft1`. Read `GET /nodes` to find the echo definition. Its wire representation is available in the fixture response during the self-test.

## Upload the input

POST the three UTF-8 bytes `abc` to `/assets` with Content-Type `text/plain`. A 201 receipt could be:

```json
{"id":"a1","mediaType":"text/plain","bytes":3,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","expiresAt":"2026-12-15T00:00:00Z"}
```

## Submit and retrieve

POST to `/jobs` with Content-Type `application/json` and Idempotency-Key `5f29c9aa-87f0-44b2-a988-f89faf793961`:

```json
{"nodeId":"org.metalinear.conformance.echo","revision":"1.0.0","inputs":{"source":{"assetId":"a1"}},"parameters":{"label":"Shot 04"},"maxCredits":0}
```

A queued acceptance is HTTP 201:

```json
{"id":"j1","state":"queued"}
```

Poll `GET /jobs/j1`. At completion an HTTP 200 response could be:

```json
{
  "id": "j1",
  "state": "succeeded",
  "chargedCredits": 0,
  "outputs": {"label":"Shot 04","copies":[{"assetId":"out1"},{"assetId":"out1"}]},
  "assets": [{"id":"out1","mediaType":"text/plain","bytes":3,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","expiresAt":"2026-12-15T00:00:00Z"}]
}
```

Fetch `GET /assets/out1`, check the receipt and import the three bytes. If the initial acceptance reply was lost, resubmit the original payload with its saved key. The backend returns HTTP 200 with the same job ID.
