# Flagsmith environment-specific feature states

Scope: FlagOps / AnandTech / `flagops_demo_feature` on a self-hosted
Flagsmith `2.295.2` instance at `http://localhost:8000`.

This document describes read-only requests. A project-level feature definition
is not an environment's feature state.

## Stable Management API endpoint

The stable endpoint for an environment's persisted default feature states is:

```text
GET /api/v1/environments/{environment_api_key}/featurestates/
```

Filter it by the feature name:

```text
GET /api/v1/environments/{environment_api_key}/featurestates/?feature_name=flagops_demo_feature
```

This is verified against the official `v2.295.2` source:

- [Environment router](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/api/environments/urls.py#L51-L68)
- [Feature-state filtering](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/api/features/views.py#L727-L757)
- [View-environment permission](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/api/features/permissions.py#L154-L185)

### Authentication

This is a Management API endpoint. Supply an organisation Management API token:

```http
Authorization: Api-Key <organisation-api-token>
```

The token requires permission to view the target environment. An OIDC-issued
`Bearer` token can also authenticate to the Management API. An environment SDK
key by itself does **not** authenticate this endpoint.

See [Management API authentication](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/docs/docs/integrating-with-flagsmith/flagsmith-api-overview/management-api/authentication.md#L26-L37).

## Read Development and Production independently

Set values using a secret manager or a non-logged-in shell. Do not enable shell
tracing (`set -x`) and do not use `curl -v`.

```bash
export FLAGSMITH_BASE_URL='http://localhost:8000'
export FLAGSMITH_API_KEY='…'
export DEV_ENVIRONMENT_KEY='…'
export PROD_ENVIRONMENT_KEY='…'
```

Development:

```bash
curl --fail-with-body --silent --show-error --get \
  -H "Authorization: Api-Key ${FLAGSMITH_API_KEY:?}" \
  --data-urlencode 'feature_name=flagops_demo_feature' \
  "${FLAGSMITH_BASE_URL}/api/v1/environments/${DEV_ENVIRONMENT_KEY:?}/featurestates/" \
| jq -e '.results | if length == 1 then .[0] | {
    feature, enabled, feature_state_value, multivariate_feature_state_values
  } else error("expected exactly one environment-default feature state") end'
```

Production:

```bash
curl --fail-with-body --silent --show-error --get \
  -H "Authorization: Api-Key ${FLAGSMITH_API_KEY:?}" \
  --data-urlencode 'feature_name=flagops_demo_feature' \
  "${FLAGSMITH_BASE_URL}/api/v1/environments/${PROD_ENVIRONMENT_KEY:?}/featurestates/" \
| jq -e '.results | if length == 1 then .[0] | {
    feature, enabled, feature_state_value, multivariate_feature_state_values
  } else error("expected exactly one environment-default feature state") end'
```

Given the recorded configuration, Development is expected to return `enabled:
true` and Production `enabled: false`. These commands are the read-only way to
verify that state.

## Stable response shape

The list response is paginated. The significant fields are:

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 123,
      "feature": 456,
      "environment": 12,
      "enabled": true,
      "feature_state_value": "optional environment value",
      "multivariate_feature_state_values": []
    }
  ]
}
```

`results[0].enabled` is the persisted environment-default enablement flag.
`feature_state_value` is a separate remote-config value and does not determine
whether the feature is enabled.

## Segments, identity overrides, and values

The stable `featurestates` endpoint intentionally excludes segment overrides
and, by default, identity overrides. That exclusion is explicit in the
[v2.295.2 view implementation](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/api/features/views.py#L888-L897).

For a complete read of one feature's environment default, typed value,
multivariate allocations, and segment overrides, use Flagsmith's official but
**experimental** endpoint:

```text
GET /api/__future__/environments/{environment_key}/features/{feature_id}/
```

It uses the same Management API authentication. Get `feature_id` from the
stable response's `feature` field, then call the endpoint once per environment:

```bash
export FEATURE_ID='…' # Numeric `feature` from the stable response.

curl --fail-with-body --silent --show-error \
  -H "Authorization: Api-Key ${FLAGSMITH_API_KEY:?}" \
  "${FLAGSMITH_BASE_URL}/api/__future__/environments/${DEV_ENVIRONMENT_KEY:?}/features/${FEATURE_ID:?}/"

curl --fail-with-body --silent --show-error \
  -H "Authorization: Api-Key ${FLAGSMITH_API_KEY:?}" \
  "${FLAGSMITH_BASE_URL}/api/__future__/environments/${PROD_ENVIRONMENT_KEY:?}/features/${FEATURE_ID:?}/"
```

The response fields that indicate enablement are
`environment_default.enabled` and, for each segment, `segment_overrides[].enabled`:

```json
{
  "environment_default": {
    "enabled": true,
    "value": { "type": "string", "value": "example" },
    "variants": []
  },
  "segment_overrides": [
    {
      "segment": { "id": 101 },
      "priority": 0,
      "enabled": false,
      "value": null,
      "variants": []
    }
  ]
}
```

For identities matching more than one segment, lower `priority` wins among
segment overrides. An identity-specific override takes precedence over segment
and environment-default state. The experimental endpoint does not include
identity overrides. Inspect a known identity's raw override separately with:

```text
GET /api/v1/environments/{environment_key}/identities/{identity_id}/featurestates/?feature_name=flagops_demo_feature
```

The experimental endpoint's status, response example, and its lack of identity
override support are documented in the
[official v2.295.2 documentation](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/docs/docs/managing-flags/updating-flags.md#L1-L42).

## SDK evaluation endpoint (optional)

For a direct SDK-style check by feature name, rather than Management API
inspection, use:

```text
GET /api/v1/flags/?feature=flagops_demo_feature
X-Environment-Key: <environment-key>
```

It returns a single evaluated flag object with an `enabled` field. The v2.295.2
source confirms this endpoint uses `X-Environment-Key` and returns a single
object when the `feature` query parameter is present:
[source](https://github.com/Flagsmith/flagsmith/blob/v2.295.2/api/features/views.py#L1077-L1128).

Do not use a no-identity SDK evaluation to infer an identity's segment or
identity-override result.

## Verification boundary

The endpoint routes, authentication requirements, and response contracts above
were verified against the official `v2.295.2` source. No authenticated request
was made while preparing this report, so no credential was read or exposed and
the current local values were not independently live-queried.
