# Match voice hosting

Voice uses a separate LiveKit SFU and authenticated coturn relay. The FastAPI
game worker issues microphone-only room tokens and owns membership; it never
carries audio packets. No recording or video service is installed.

The production hostname pair is `voice.snakesgo.com` and `turn.snakesgo.com`.
Both DNS A records must point directly to the VPS. Obtain a public certificate
covering both names using the existing HTTP ACME webroot.

## Server configuration

- Render the two `.example` configuration files into `/etc/snickz/voice/`.
  Replace the public IPv4, the gateway of the `snickz_runtime` Docker network,
  and independently generated API and TURN secrets. Keep secrets out of Git.
- The directory is owned by root with group `65532` and mode `0750`; service
  configurations and `turn.secret` use mode `0640`. Certificates copied into
  `certs/` use the same group and permissions.
- Install the provided Compose file as `/etc/snickz/voice/compose.yml` and the
  Nginx template as a separate enabled site. Validate Nginx before reloading.
- LiveKit HTTP/control binds only to loopback and the game network gateway.
  Only `/rtc` signalling and a health check are exposed by the voice proxy.
- Allow TCP `7881` and `5349`, UDP `3478`, `7882–7885`, and `55000–55239`.
  Existing HTTPS remains on port `443`. TURN/TLS uses explicit port `5349`;
  networks that allow only TCP `443` require a separate TURN ingress.
- coturn credentials expire and relay permissions are restricted to the SFU's
  public IP, with allocation and bandwidth quotas. LiveKit creates credentials
  from the shared secret; the shared secret is never sent to browsers.

Set these values in the existing protected API environment file:

```dotenv
VOICE_ENABLED=true
LIVEKIT_URL=wss://voice.snakesgo.com
LIVEKIT_API_URL=http://<game-docker-gateway>:7880
LIVEKIT_API_KEY=<generated-api-key>
LIVEKIT_API_SECRET=<generated-api-secret>
```

The signed webhook targets `http://127.0.0.1:8010/api/voice/webhook` from the
host-network voice service. Webhooks and reconciliation enforce game membership
after queue departures, deaths, cash-outs, disconnects, and round completion.

## Certificates and operations

Copy the renewed full chain and private key into the protected `certs/` directory
from a Certbot deploy hook, then restart only the TURN container. Reload Nginx to
apply the renewed signalling certificate. This does not restart the game API.

```sh
docker compose -f /etc/snickz/voice/compose.yml up -d
curl --fail https://voice.snakesgo.com/health
```

Verify two isolated voice clients can publish and receive audio over both direct
ICE and forced TURN. Operator-only `qa-voice-*` rooms can be created through the
private SFU API and deleted afterward without creating game accounts or ledger
records. Normal clients only receive tokens for their server-authorized match.
Run the backend and frontend lifecycle/moderation tests before release. Drain
active games before replacing the API worker. To disable new voice joins, set
`VOICE_ENABLED=false` and perform the same safe API rollout.

When rolling back to an API release that predates voice support, stop the voice
services before replacing the API: `docker compose -f
/etc/snickz/voice/compose.yml stop livekit turn`. This disconnects existing audio
sessions; an older API has no membership reconciliation or voice-ban enforcement.
Keep both services stopped until a healthy voice-aware API is restored. Expiring
join tokens alone does not disconnect participants who have already joined.
