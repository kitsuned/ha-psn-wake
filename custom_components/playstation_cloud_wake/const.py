"""PSN Remote Play constants; provenance is documented in docs/protocol.md."""

DOMAIN = "playstation_cloud_wake"
CLIENT_ID = "ba495a24-818c-472b-b12d-ff231c1b5745"
# Public Remote Play application credential, not an account credential.
CLIENT_SECRET = "mvaiZkRsAsI1IBkY"
AUTHORIZE_URL = "https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/authorize"
TOKEN_URL = "https://auth.api.sonyentertainmentnetwork.com/2.0/oauth/token"
REDIRECT_URI = "https://remoteplay.dl.playstation.net/remoteplay/redirect"
SCOPE = (
    "psn:clientapp referenceDataService:countryConfig.read "
    "pushNotification:webSocket.desktop.connect sessionManager:remotePlaySession.system.update"
)
API_BASE = "https://web.np.playstation.com/api"
CLIENTS_URL = f"{API_BASE}/cloudAssistedNavigation/v2/users/me/clients"
COMMANDS_URL = f"{API_BASE}/cloudAssistedNavigation/v2/users/me/commands"
SESSIONS_URL = f"{API_BASE}/sessionManager/v1/remotePlaySessions"
REQUEST_TIMEOUT = 15
