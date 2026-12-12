# Metalinear Studio Backend Protocol

Implementer preview **0.1.0-draft.2** · 12 December 2026. This draft describes how one user-selected server can provide Studio’s sign-in, discoverable processing nodes, assets and jobs. Production Studio adoption is a later milestone.

Read the [protocol](SPECIFICATION.md) and [OpenAPI 3.1 contract](openapi.yaml). The [developer page](https://metalinear.ai/help/studio-protocol) carries the draft and its downloads. Follow the [worked HTTP example](EXAMPLE.md). File interoperability questions against the exact version in [GitHub Issues](https://github.com/metalinear/studio-protocol/issues).

Track implementation and release in the [five-milestone checklist](ROADMAP.md).

## Moving from draft 1

Studio 0.99.64 (104) supports both drafts with explicit selection. Keep serving [draft 1](https://github.com/metalinear/studio-protocol/releases/tag/v0.1.0-draft.1) for existing pins. Draft 2 adds a required stable account ID, optional port formats and per-node credit ceilings, and specifies retry identity and safe error details. See the protocol for the Studio beta’s supported formats and limits.

## Run the suite

Use Python 3.10 or newer. Run these commands from the unpacked release or repository root.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python check.py --self-test
```

The self-test runs ten HTTP test groups against a temporary loopback fixture with two disposable principals, plus two offline checks of the schemas and worked example. For your implementation, enable the free echo node described in the specification, set the environment variable STUDIO_TEST_TOKEN to a test credential, and run the following command.

```sh
python check.py --origin https://studio-backend.example
```

The runner uses only the advertised base path for this exact draft. It uploads a small UTF-8 asset and submits the free echo node with a zero credit ceiling. Set `STUDIO_TEST_ROTATED_TOKEN` to a second valid credential for the **same principal**. Set `STUDIO_TEST_OTHER_TOKEN` to a credential for a **different principal** to include ownership checks. Use all three for a complete run. The report lists skipped checks. The rotation test checks continuity while both credentials work. Test actual revocation separately. A missing primary token, a schema mismatch or a failed assertion produces a nonzero exit. Use the named failure to find the operation in the OpenAPI document. Fixture mode demonstrates the suite locally. A pass against an independent deployment is a separate result.

## Release contents

- [SPECIFICATION.md](SPECIFICATION.md) defines client and server behavior, compatibility, lifecycle and retirement.
- [openapi.yaml](openapi.yaml) defines all HTTP operations and declarative node schemas.
- [check.py](check.py) tests the server over HTTP. [fixture.py](fixture.py) implements the test-only echo operation.
- [requirements.txt](requirements.txt) lists the validator dependencies.

Stable API support periods in this draft are proposed for review. The draft version itself carries no stable support guarantee.

## License

Copyright 2026 Metalinear Digital Ltd. The specification, schemas, examples and compatibility suite in this repository are licensed under [Apache License 2.0](LICENSE).
