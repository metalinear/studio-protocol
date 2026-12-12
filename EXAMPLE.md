# Walk through one execution

These sample identifiers are illustrative. The runner generates fresh ones.

## Choose the version

An anonymous GET to `https://backend.example/.well-known/metalinear-studio` returns the following response.

```json
{
  "protocol": "metalinear-studio",
  "versions": [{
    "version": "0.1.0-draft.2",
    "status": "draft",
    "basePath": "/v/draft2",
    "auth": {"method": "bearer-key"},
    "capabilities": []
  }]
}
```

After the user selects this exact draft, send the backend-issued bearer credential to versioned operations at `https://backend.example/v/draft2`. Read `GET /nodes` to find the echo definition. The server returns HTTP 200 with the following catalogue.

```json
{
  "principalId": "acct_M7ix",
  "nodes": [{
    "id": "org.metalinear.conformance.echo", "revision": "1.0.0", "title": "Echo",
    "cost": "free", "generative": false,
    "inputs": [
      {"id":"source","title":"Source","kind":"asset.text","mediaTypes":["text/plain"],"many":false,"required":true}
    ],
    "outputs": [
      {"id":"label","title":"Label","kind":"text","many":false,"required":true},
      {"id":"copies","title":"Copies","kind":"asset.text","mediaTypes":["text/plain"],"many":true,"required":true}
    ],
    "parameters": [{"id":"label","title":"Label","kind":"text","required":false,"default":""}]
  }]
}
```

## Upload the input

POST the three UTF-8 bytes `abc` to `/assets` with Content-Type `text/plain`. A 201 receipt could look like this.

```json
{"id":"a1","mediaType":"text/plain","bytes":3,"sha256":"ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad","expiresAt":"2026-12-15T00:00:00Z"}
```

## Submit and retrieve

POST to `/jobs` with Content-Type `application/json` and Idempotency-Key `5f29c9aa-87f0-44b2-a988-f89faf793961`.

```json
{"nodeId":"org.metalinear.conformance.echo","revision":"1.0.0","inputs":{"source":{"assetId":"a1"}},"parameters":{"label":"Shot 04"},"maxCredits":0}
```

A queued acceptance is HTTP 201.

```json
{"id":"j1","state":"queued"}
```

Poll `GET /jobs/j1`. At completion an HTTP 200 response could look like this.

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

## Recover or diagnose a failure

After rotating the key, request `GET /nodes` with the replacement. If the principal is still `acct_M7ix`, poll `/jobs/j1` or replay the exact saved submission if the ID is unknown. Reuse the original `assetId` and idempotency key. Changing the label under the same key would return HTTP 409 with code `idempotency_conflict`.

To exercise a failed execution, send a new key with label `__studio_fail__`. The final job can arrive immediately with HTTP 201 or later during polling with HTTP 200.

```json
{"id":"j2","state":"failed","chargedCredits":0,"error":{"code":"fixture_failed","message":"Simulated provider rejection."}}
```

For a separate metered node, advertise `credits-v1` in discovery. If `creditCeiling` is 8 and the user sets a limit of 5, submit `maxCredits` of 5. If the operation needs 6, reject the request with HTTP 422 before creating a job.

```json
{"code":"credit_limit","message":"This operation needs 6 credits. Review the limit before retrying."}
```
