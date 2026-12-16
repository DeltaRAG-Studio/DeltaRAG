# 企业工作区 OIDC 单点登录（预览）

DeltaRAG Studio 是 OIDC 客户端，企业自行部署或选用身份提供商（IdP）。
每个 Enterprise 工作区可选配一个 IdP；默认关闭，不替代原有密码、Passkey 或平台 OAuth。

## 管理员接入

1. 由平台管理员在「设置 → 身份」设置 **Studio 公开访问地址（Public Base URL）**。
   填写实际访问的 HTTPS 来源，例如 `https://studio.example.com`，不要加子路径。
   如果前面有反向代理，请在该地址对浏览器提供 Studio 和回调路由。
2. 用原 DeltaRAG 账号登录，切换到 Enterprise 工作区，进入「设置 → 个人资料」
   （`/settings/profile`），找到「企业单点登录」。复制页面显示的精确回调地址：
   `https://studio.example.com/api/v1/auth/sso/callback`。
3. 在企业 IdP 注册一个 **机密 Web 应用客户端**，以第 2 步的地址作为允许的重定向地址。
   启用授权码流程、PKCE S256 和 RS256 ID Token。IdP 须提供可从 Studio 访问的
   HTTPS Discovery、Token 和 JWKS 端点，并支持 `client_secret_basic` 或
   `client_secret_post`。填写 Discovery 公布的精确 `issuer`、Client ID 和 Client Secret。
   私网 IdP 端点不在本版支持范围内。密钥保存后不回显；同一客户端轮换密钥时填写新值。
4. 保存草稿，点「试登录」并通过 IdP 登录。回到 Studio 后启用**可选 SSO**；
   试登录只确认配置，不创建本地账号、不绑定，也不会替换当前浏览器会话。

## 成员首次使用

- **已有账号**：先用原方法登录 DeltaRAG，进入对应工作区的个人资料，点「绑定当前账号的企业身份」。
  绑定要求近期完成的 DeltaRAG 登录；超过十分钟请先重新登录。通过 IdP 后，再用管理员分享的
  工作区 SSO 链接登录。即使邮箱相同，系统也不会自动绑定已有账号。
- **新成员**：打开一次性工作区邀请链接，选择「使用企业 SSO 接受邀请」。
  IdP 的 ID Token 必须包含与邀请一致的邮箱和 `email_verified: true`。首次进入还需接受
  Studio 条款。只按邀请授予成员或只读访客角色；IdP 声明不会提升权限。
  如果 IdP 无法提供已验证邮箱，可先按原注册方式接受邀请，再显式绑定。

SSO 登录会话只用于发起它的工作区；原有账号若是管理员，使用该会话最多获得成员权限。
个人资源、密码、Passkey、平台和工作区管理仍由原 DeltaRAG 登录处理。

## 变更与恢复

停用 SSO 或保存新的 IdP 配置后，旧的 SSO 登录会话和进行中的 SSO 回调即失效，
原有 DeltaRAG 登录方式和会话不受影响。修改配置后需要重新试登录，再重新启用。
切换 Issuer 后，已有用户需在新 IdP 重新绑定。

管理员可以在同一页配置登录按钮名称、scope、客户端认证方式（自动、HTTP Basic 或 POST）、
登录 prompt、邮箱和用户名声明、允许的邮箱域名，以及是否要求 `email_verified=true`。
勾选“成员必须使用 SSO”后，密码、Passkey、平台 OAuth、邮箱验证会话和密码重置会话不再签发；
API Key 仍可用。默认仍允许工作区管理员使用本地登录。工作区所有者始终可以用密码登录，
避免把工作区锁在外面。试登录和绑定仍强制 `prompt=login`。PKCE S256 和 RS256 不能关闭。

不含 SAML、SCIM、IdP 组到角色的映射或厂商专用适配。IdP 声明不会提升权限。
