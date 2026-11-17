# Optional Frigate Setup

Frigate is optional; the main app works without it. This integration only supplies camera frames. Frigate object labels/tracks are metadata and are never converted to physical dimensions.

## Host considerations

Frigate is a separate Docker service. Its official docs recommend Linux/bare metal; Windows is not officially supported, and WSL/VM device passthrough can be difficult. Confirm a working Docker host and camera stream first.

## Compose template

1. Copy `frigate/config/config.yml.example` to `frigate/config/config.yml`.
2. Replace the sample stream with a reachable RTSP camera URL. Protect the config because it may contain camera credentials.
3. Review `docker-compose.frigate.yml`; remove the optional USB device mapping if no Coral device is installed.
4. From the project folder run:

```powershell
docker compose -f docker-compose.frigate.yml config
docker compose -f docker-compose.frigate.yml up -d
docker compose -f docker-compose.frigate.yml logs -f frigate
```

The template follows the current Frigate stable image tag. For a controlled deployment, pin a specific release tag after validating it. It maps port 8971 for authenticated UI/API, 8554 for RTSP restream, and 8555 for WebRTC. Streamlit uses only API snapshot and restream frame access; it does not serve WebRTC.

## App connection

Set in `.env`:

```dotenv
FRIGATE_URL=http://FRIGATE_HOST:8971
FRIGATE_USERNAME=your_user
FRIGATE_PASSWORD=your_password
FRIGATE_BEARER_TOKEN=
FRIGATE_TIMEOUT_SECONDS=3
FRIGATE_RETRIES=1
```

Use a Frigate user permitted to view camera resources. Alternatively, provide a bearer token using the token setting. Do not paste credentials into source code or share `.env`.

In the app open **Frigate Cameras**, test connectivity, choose a discovered camera, then fetch a still frame or go2rtc restream frame. The configured Frigate camera name must also be a go2rtc stream name for RTSP frame retrieval. If the Frigate API or stream is down, the UI reports **Not connected** or an unavailable camera and upload/local camera paths remain available.

The adapter uses documented Frigate routes: `/api/version`, `/api/config`, `/api/events`, `/api/{camera_name}/latest.jpg`, and `/api/go2rtc/streams`. The RTSP restream follows the documented `rtsp://<frigate_host>:8554/<camera_name>` pattern. No Frigate instance or Docker camera connection was available for live testing in this project environment.

References: [Frigate installation](https://docs.frigate.video/frigate/installation/), [camera configuration](https://docs.frigate.video/configuration/cameras/), [go2rtc](https://docs.frigate.video/configuration/go2rtc/), [restream](https://docs.frigate.video/configuration/restream/), and [HTTP API](https://docs.frigate.video/integrations/api/frigate-http-api/).
