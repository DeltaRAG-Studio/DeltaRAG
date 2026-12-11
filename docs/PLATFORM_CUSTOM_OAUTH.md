# Platform custom OAuth

These settings apply to **platform** custom providers (Settings → Others). They are not workspace SSO settings.

- Configure public HTTPS authorization, token and UserInfo URLs. Credentials and fragments are not allowed in URLs. Server requests validate the destination at connection time and never follow redirects. The provider must support authorization codes and should enforce S256 PKCE.
- If the scopes contain `openid`, configure the provider's exact issuer and JWKS URL. DeltaRAG checks the signed ID token, issuer, audience, timestamps and nonce, and checks that UserInfo returns the same subject. Plain OAuth providers instead need to return a stable subject or account ID.
- Select `client_secret_post` or `client_secret_basic` to match the provider's registration. An exchange uses only the configured method.
- Existing accounts are not linked by email. To link, sign in with a password or passkey, then start the connection from Profile within 15 minutes. New account registration requires a provider-verified email and remains subject to the application's signup and invite rules.

## Upgrading an existing custom provider

Existing custom providers must be reviewed and saved again before they can sign users in. Keep a working local admin login while doing this. If an account only uses custom OAuth, set up a password or passkey before upgrading; otherwise it will need an account recovery path to re-link. Fill in any missing OIDC fields, update endpoints to HTTPS, and rotate any client secret previously sent over HTTP. Users should disconnect the old link in Profile and explicitly re-link from a fresh password or passkey session. Changing a provider's identity endpoints, scopes or client ID also requires re-linking. Pending OAuth starts expire after ten minutes, and each source has a limited number of pending starts. Behind a reverse proxy, configure the trusted proxy addresses so independent clients are counted separately. Existing app sessions are not bulk-revoked by this update; review affected accounts and revoke sessions separately if there was prior exposure.
