# PSN protocol and provenance

Research date: 2026-12-02. All source links pin the exact inspected revisions.
Protocol details below come from upstream source inspection; manual validation is described below.

| Project | Revision | Relevant source |
| --- | --- | --- |
| Chiaki-ng | `43728af2e639fecb8a7af1cd68c29820a40de973` | [holepunch.c](https://github.com/chiaki-ng/chiaki-ng/blob/43728af2e639fecb8a7af1cd68c29820a40de973/lib/src/remote/holepunch.c), [psnaccountid.h](https://github.com/chiaki-ng/chiaki-ng/blob/43728af2e639fecb8a7af1cd68c29820a40de973/gui/include/psnaccountid.h), [psnaccountid.cpp](https://github.com/chiaki-ng/chiaki-ng/blob/43728af2e639fecb8a7af1cd68c29820a40de973/gui/src/psnaccountid.cpp), [psntoken.cpp](https://github.com/chiaki-ng/chiaki-ng/blob/43728af2e639fecb8a7af1cd68c29820a40de973/gui/src/psntoken.cpp) |
| Chiaki-lg | `d3f216991036178cbba922692031cf68dcf7905f` | [main.c, direct cloud wake implementation](https://github.com/TacticalBill/chiaki-lg/blob/d3f216991036178cbba922692031cf68dcf7905f/src/main.c#L247) |
| PlayStationSharp | `3b804140fc83305a2099b9c6ee22c22adc303abc` | [Account.cs / WakeUpPs5Console](https://github.com/grill2010/PlayStationSharp/blob/3b804140fc83305a2099b9c6ee22c22adc303abc/PlayStationSharp/API/Account.cs#L88), [Auth.cs](https://github.com/grill2010/PlayStationSharp/blob/3b804140fc83305a2099b9c6ee22c22adc303abc/PlayStationSharp/API/Auth.cs) |
| Chiaki-ng-core | `dfda50545769cdb3419e46314fbc869936fc2aa8` | [CAN client contract](https://github.com/chiaki-ng/chiaki-ng-core/blob/dfda50545769cdb3419e46314fbc869936fc2aa8/src/core/psn/rest/cloud_assisted_navigation/cloud_assisted_navigation.hpp), [session manager contract](https://github.com/chiaki-ng/chiaki-ng-core/blob/dfda50545769cdb3419e46314fbc869936fc2aa8/src/core/psn/rest/session_manager/session_manager.hpp) |

## OAuth and identity

Use Sony's authorization page, with the public Windows Remote Play client ID
`ba495a24-818c-472b-b12d-ff231c1b5745` and public application secret
`mvaiZkRsAsI1IBkY`, as in Chiaki-ng. This application secret is not a user's PSN secret.

Authorization endpoint:
`https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/authorize`.
Redirect URI: `https://remoteplay.dl.playstation.net/remoteplay/redirect`.
Parameters include `response_type=code`, `service_entity=urn:service-entity:psn`,
`client_id`, `redirect_uri`, `duid`, `scope`, and the display parameters in `auth.py`.
This integration additionally binds the manually pasted redirect to a random OAuth `state`
and validates the exact Sony origin and path. State must be preserved in the redirect.
It does not ask HA to serve Sony's registered redirect URI or collect a PSN password.

Scopes, matching Chiaki-ng's login/token code:

```text
psn:clientapp
referenceDataService:countryConfig.read
pushNotification:webSocket.desktop.connect
sessionManager:remotePlaySession.system.update
```

Token endpoint: `https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/token`.
HTTP Basic application credentials; form-encoded body includes `grant_type`,
`code` or `refresh_token`, `scope`, and `redirect_uri`. Refresh expiry is taken from
`expires_in`, never a fixed presumed token lifetime. Refresh tokens are saved when rotated.

Chiaki-lg instead uses `https://ca.account.sony.com/api/authz/v3/oauth/token`.
The implementation here consistently follows Chiaki-ng's endpoint for both grants and
account introspection; it does not automatically retry grants against another endpoint.
These are private Sony APIs and live availability requires a real account test.

Account ID: GET `<token endpoint>/<URL-encoded access token>` with Basic application auth;
read decimal `user_id`. This follows `PSNAccountID::handleAccessTokenResponse` and
`handUserIDResponse`. Keep the account ID as a decimal string, converting it to an integer
only for `initialParams`. Chiaki's little-endian uint64 base64 registration value is not needed.
The token-bearing introspection URL must never be logged.

Client DUID: `0000000700410080` + 16 cryptographically random bytes in lowercase hex
(48 characters), matching `chiaki_holepunch_generate_client_device_uid`.
Generate once per account setup, store in HA config entry, reuse for authorization/reauth.
Session creation uses the upstream literal `deviceUniqueId: "me"`; PSN resolves this from
its token binding. Setup and reauthentication use the Sony authorization-code flow;
manual import of tokens from other clients is not supported.

The full refresh token returned by Sony, including any `v3.` prefix, is preserved. Chiaki-lg's stripping of
that prefix, disabling TLS certificate checks, fixed client seed, and logging of tokens
are deliberately not reproduced. Its cloud wake code is inspected as protocol evidence;
no unlicensed Chiaki-lg source is copied into this project.

## Console discovery

Bearer authorization and GET:

```text
https://web.np.playstation.com/api/cloudAssistedNavigation/v2/users/me/clients
  ?platform=PS5&includeFields=device&limit=10&offset=0
```

Paginate by ten until a short page, with a safety limit. Read `clients[].duid`,
`clients[].platform`, `clients[].device.name`, `clients[].device.enabledFeatures`.
Only PS5 clients with `remotePlay` enabled create buttons. DUID is a 32-byte hex identifier.
This metadata describes Remote Play eligibility, not the current power state.

## Minimal source-supported wake sequence

All following URLs use `https://web.np.playstation.com/api`.
All requests use Bearer authorization. JSON requests use
`Content-Type: application/json; charset=utf-8`; the client sends `User-Agent: RpNetHttpUtilImpl`.
No manually overridden Host header, IP, MAC, local UDP, STUN, port forwarding or inbound
network connection is used. NAT/CGNAT location does not affect these outbound HTTPS calls;
Sony's delivery still depends on the console's connectivity and account settings.

1. POST `/sessionManager/v1/remotePlaySessions`:

   ```json
   {"remotePlaySessions":[{"members":[{"accountId":"me","deviceUniqueId":"me","platform":"me","pushContexts":[{"pushContextId":"<random UUIDv4>"}]}]}]}
   ```

   Read `remotePlaySessions[0].sessionId` and validate member `accountId` against the
   configured account. Save session ID before issuing the command, including across HA
   restarts. Chiaki-lg supplies a random UUID instead of opening a push WebSocket.
   This integration follows that minimal path. Full Chiaki-ng obtains a push context
   using a WebSocket because it proceeds with a Remote Play connection.

2. POST `/cloudAssistedNavigation/v2/users/me/commands`:

   ```json
   {"commandDetail":{"commandType":"remotePlay","duid":"<console DUID>","messageDestination":"SQS","parameters":{"initialParams":"<JSON text>"},"platform":"PS5"}}
   ```

   `initialParams` is a **string containing JSON**, not a nested object:

   ```json
   {"accountId":1234567890123456789,"roomId":0,"sessionId":"<session UUID>","clientType":"Windows","data1":"<base64 16 random bytes>","data2":"<base64 16 random bytes>"}
   ```

   `json.dumps` handles both serialization layers without hand-built escaping. A 2xx
   means command submission succeeded. An empty 2xx body is accepted; `commandId` is
   optional for this use. It does not prove that the PS5 has woken.

3. In `finally`, DELETE `/sessionManager/v1/remotePlaySessions/<sessionId>/members/me`.
   Accept 2xx or 404 as complete. This leaves our session membership; it never sends a
   rest-mode or power-off command. Chiaki-lg cleans up immediately after its wake POST;
   this integration follows that sequence rather than holding a streaming session open.

The command POST is what targets the PS5; creating a session alone cannot select a console.
No request goes to `/sessionMessage` and no offer/answer, RUDP or audiovisual stream is sent.
This is the smallest sequence supported by the selected modern upstream implementations,
not a claim that Sony could never accept an even shorter undocumented sequence.

PlayStationSharp is a useful historical cross-check: it posts `remotePlay` with SQS,
random data1/data2 and account ID, but uses `.net`/CAN **v1**, platform **PROSPERO**, an
empty session ID and an object-valued `initialParams`. Those differences are not mixed
into the newer `.com`/CAN **v2**, **PS5**, session-based request format.

## Failure semantics and resource ownership

- Access tokens are refreshed on demand 60 seconds before expiry; an asyncio lock prevents
  concurrent refresh. A definitive API 401 permits one refresh and one retry. A second 401
  or `invalid_grant` starts HA reauthentication. 403 is reported as an access/scope error.
- 429 and 5xx with `Retry-After` establish a client cooldown (seconds or HTTP date; invalid
  values default to 60 seconds). Calls fail with a wait time rather than sleeping inside
  an automation. Subsequent requests, including cleanup, respect the cooldown.
- No automatic replay after timeouts, transport failures, 429 or 5xx. In particular a POST
  may have been accepted even when its response was lost. Explicit 401 rejection is the
  sole automatic request replay case.
- A lock shared across account entries serializes operations for the same console DUID.
  Different PS5s can be woken concurrently.
- Known session IDs remain persisted after cleanup failure. Before another wake, and on
  entry setup after restart, retry the idempotent DELETE first. Failure prevents creation
  of another session. An automation failure can therefore mean the wake was submitted
  but cleanup failed; consult the error and do not assume power is off.
- Cancellation during creation waits for the bounded response to recover the ID, then
  cleans up. Cancellation during command submission also cleans up. Unload and HA stop
  cancel active wakes and wait for cleanup without closing HA's shared aiohttp session.
- Every HTTP request has a 15-second total timeout; cancellation can therefore take longer
  than one request while creation/cleanup finish. TLS verification stays enabled and
  redirects are disabled, protecting authorization headers and token-bearing URLs.
- A session-create timeout, invalid JSON or a response without a usable session ID can
  leave an unknown orphan session on Sony's side. There is no source-supported targeted
  DELETE without its ID. The integration reports uncertainty and never repeats creation
  automatically or deletes unrelated sessions.
- HA config-entry persistence follows HA's normal storage scheduling, not synchronous
  disk fsync. A host crash in the small interval after Sony rotates a token or creates a
  session and before HA flushes config storage can still lose the newest value.

## Evidence boundary

Automated tests run actual Home Assistant lifecycle, config flows, registries and actions,
with intercepted Sony responses; a separate localhost TCP test exercises aiohttp itself.
They verify request formats, refresh serialization, rotation persistence, reauth, error
handling, cancellation, cooldowns and cleanup. Manual setup and real PS5 cloud wake were confirmed
in an interactive Home Assistant instance. This validates that setup, not every account,
firmware or network combination.
The implementation used for that test omits the push WebSocket and immediately cleans up
the session after command submission. Do not infer power from PSN presence or from the
button's last-pressed timestamp.
