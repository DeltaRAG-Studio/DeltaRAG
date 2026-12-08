# Document connectors

DeltaRAG imports read-only copies of external files into a knowledge base. Documents show the source provider beside the title, and updates use the existing document's version history.

## Maturity

| Provider | Status | What has been verified |
| --- | --- | --- |
| GitHub | General availability | A real repository import and a manual commit switch were checked on 2026-12-08. Following a branch as it moves on its own has not been rechecked for this release. |
| Google Drive | Beta | No real-account import, poll, and revoke pass yet. |
| SharePoint / OneDrive | Beta | No real-account import, poll, and revoke pass yet. |
| Notion | Beta | No real-account import, poll, and revoke pass yet. |
| Feishu / Lark | Beta | No real-account import, poll, and revoke pass yet. |
| Confluence Cloud | Beta | No real-account import, poll, and revoke pass yet. |
| WeChat iLink | Preview | QR linking is implemented. A real-account direct-message round trip has not been recorded. |

Beta and Preview providers share these limits: a provider response is capped at 8 MB, polling defaults to five minutes, and deleting a file at the source leaves the imported copy and its history in place. Disable the connector or channel to stop new imports and replies. Studio shows a Beta or Preview label on these options.

## Choose where to configure a connector

| Settings | Who configures it | Who imports from it |
| --- | --- | --- |
| `/settings/others` | Platform administrators | Platform administrators in the selected workspace |
| `/settings/teams` | Workspace administrators | Members with write access to the destination knowledge base |
| `/settings/profile` | The signed-in user, when the workspace permits personal resources | The owner, subject to destination permissions. A workspace or platform administrator must acknowledge publishing to a shared knowledge base. |

Store credentials in the connector form. DeltaRAG encrypts saved credentials, so persist the deployment master key alongside backups. Only platform administrators can reference supported server environment variables. Grant the external credential access to the smallest document subtree needed.

## Set up a source

| Provider | Configuration |
| --- | --- |
| GitHub | Repository owner, name, branch, tag, or commit, and a documentation directory. Enable repository-root access for a documentation-only repository. Imports accept documentation file extensions only. A fine-grained token with read access to repository contents is needed for private repositories. Select a branch to follow updates. |
| Google Drive | Folder ID and a Drive read-only access token, or OAuth client credentials and a refresh token. Google Docs and Sheets are exported as text. |
| SharePoint / OneDrive | Microsoft Graph drive ID, SharePoint tenant host or `api.onedrive.com`, and an optional folder ID. Supply a Graph access token or configure Microsoft OAuth with a directory ID. Grant read access to the target drive. |
| Notion | Page ID and an integration token. Share that page with the integration. Child pages import as Markdown. |
| Feishu / Lark | Region, Drive folder token, and the app ID and secret of a read-enabled app with access to that folder. |
| Confluence Cloud | Atlassian site name, parent page ID, email, and API token. Child pages import as Markdown. |

## Import and update documents

From **Documents**, open **Upload** and select the connector import tab. Browse into folders, select files or folders, then acknowledge that readers of the destination knowledge base can read the imported copies. Select **Automatically update** to poll for changes. The default interval is five minutes.

A job accepts up to 50 selections and imports up to 200 files across six levels of folders. Provider response limits apply, with a maximum response size of 8 MB. You can import a narrower subtree in a separate job if needed.

Polling adds newly discovered files and creates a document version when an upstream revision changes. A source deletion leaves the imported copy and its history in place. DeltaRAG permissions govern the copy, including when source permissions change. Disable the connector to stop its imports and scheduled updates.
