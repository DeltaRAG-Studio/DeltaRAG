import { ArrowLeft, FileText, Globe, ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { BrandLogo } from "@/components/ui/BrandLogo";
import { Badge } from "@/components/ui/primitives";
import { useI18n, type Locale } from "@/i18n";

type Section = { heading: string; body: string[] };

const CONTENT: Record<Locale, Record<"terms" | "privacy", Section[]>> = {
  zh: {
    terms: [
      {
        heading: "1. 这段关系是什么",
        body: [
          "DeltaRAG Studio 是采用 Apache-2.0 许可证发布的开源软件。本页面的《用户协议》约束你使用由本实例运营者部署的在线服务；它不改变、也不限制你依据 Apache-2.0 许可证对源码享有的任何权利。",
          "如果你在自己的服务器上部署 DeltaRAG，你就是该实例的运营者，负责账号、工作区、数据与访问策略的管理。",
        ],
      },
      {
        heading: "2. 账号与工作区",
        body: [
          "首次注册的账号会成为该实例的平台管理员，并可创建或管理全部工作区与平台级策略。你应提供真实、可用的联系方式，妥善保管密码、通行密钥与第三方登录凭据。",
          "平台管理员可以管理用户角色、限制注册域名或关闭开放注册，工作区管理员可在所属工作区内邀请与管理成员；成员应只访问自己被授权的工作区与知识库。",
        ],
      },
      {
        heading: "3. 可接受的使用",
        body: [
          "不得上传违法内容、恶意代码或侵犯他人权利的材料；不得绕过权限边界访问其他工作区的知识库、对话或文件；不得对服务进行拒绝服务攻击、未授权的渗透测试或大规模抓取。",
          "你对自己提交的文档、对话与分享链接负责。公开分享链接一旦创建，任何持有链接的人都可以读取其中的对话快照。",
        ],
      },
      {
        heading: "4. 你的内容",
        body: [
          "你保留对上传文档、对话与编辑内容的所有权利。为提供索引、检索、差分与分享能力，服务会在运营者配置的存储中处理这些内容。",
          "当你选择将对话分享到其他工作区或公开链接时，你授权服务向对应范围的访问者展示该对话快照，直到你撤销分享。",
        ],
      },
      {
        heading: "5. 开源许可",
        body: [
          "源码依据 Apache License 2.0 提供，包含专利授权与免责条款。你可以复制、修改、分发与商用，但需保留版权与许可声明。",
          "本协议仅覆盖在线服务的使用行为；与源码分发相关的条款以仓库中的 LICENSE 文件为准。",
        ],
      },
      {
        heading: "6. 免责声明与责任限制",
        body: [
          "服务按「现状」提供，不承诺不中断、无错误或适合特定用途。检索结果、AI 生成内容与模型输出可能不准确，重要决策应由人工复核。",
          "在适用法律允许的范围内，运营者不对间接损失、数据丢失或业务中断承担责任。",
        ],
      },
      {
        heading: "7. 变更与终止",
        body: [
          "运营者可能更新本协议并调整服务功能。重大变更会在登录页或应用内提示。你可以随时停止使用并请求删除账号；管理员也可在违规时暂停或终止访问。",
        ],
      },
    ],
    privacy: [
      {
        heading: "1. 我们处理哪些数据",
        body: [
          "账号信息：邮箱、用户名、密码哈希、角色、工作区归属、第三方登录标识与头像。",
          "内容数据：你上传或编辑的文档、解析出的分块与向量、对话消息、附件与分享设置。",
          "运行数据：会话 Cookie、语言与主题偏好、编辑器草稿、检索日志与错误诊断信息。",
        ],
      },
      {
        heading: "2. 数据存放在哪里",
        body: [
          "DeltaRAG 默认可在本地以 SQLite 运行，也可连接运营者自建的 PostgreSQL、对象存储与向量服务。数据不会发送到 DeltaRAG 项目维护者。",
          "订阅的模型服务（例如 DashScope、OpenAI 兼容服务、Ollama）、OAuth 登录与 SMTP 邮件由运营者配置，相关内容会按对应请求发送给这些第三方。",
        ],
      },
      {
        heading: "3. 用途与保留",
        body: [
          "数据用于提供登录、索引、检索、对话、差分、分享与 AI 辅助写作功能，以及保障安全与排查故障。",
          "保留期限由实例运营者决定。删除文档会按增量引擎规则归档或清除；删除对话会移除消息与分享链接；删除账号会移除其会话。",
        ],
      },
      {
        heading: "4. 分享与公开链接",
        body: [
          "默认情况下对话仅自己可见。当你主动分享时，可以选择当前工作区、指定其他工作区或完全公开。",
          "公开链接不需要登录即可读取对话快照。请勿在公开对话中放置敏感信息；撤销分享会立即使旧链接失效。",
        ],
      },
      {
        heading: "5. 本地存储与 Cookie",
        body: [
          "服务使用 HttpOnly 会话 Cookie 维持登录状态，并在浏览器本地保存语言、主题、引导进度、已读版本与编辑草稿。清除站点数据会一并移除这些偏好。",
        ],
      },
      {
        heading: "6. 安全措施",
        body: [
          "密码使用加盐哈希存储；模型密钥在设置中以加密形式保存；工作区与资源访问经过角色与归属校验；公开分享只暴露只读快照。",
          "没有任何系统能保证绝对安全。发现漏洞时请通过仓库的安全渠道联系运营者，而不要公开披露可利用细节。",
        ],
      },
      {
        heading: "7. 你的选择",
        body: [
          "你可以查看与修改个人资料、导出对话、删除文档或对话、撤销分享，并联系管理员删除账号。若需了解某实例的具体保留策略，请联系该实例的运营者。",
        ],
      },
    ],
  },
  en: {
    terms: [
      {
        heading: "1. What this relationship covers",
        body: [
          "DeltaRAG Studio is open-source software released under the Apache License 2.0. These Terms govern your use of an online instance operated by whoever deployed it; they do not change or restrict any rights the licence grants you in the source code.",
          "If you host DeltaRAG yourself, you are the operator of that instance and are responsible for its accounts, workspaces, data, and access policies.",
        ],
      },
      {
        heading: "2. Accounts and workspaces",
        body: [
          "The first registered account becomes the platform administrator for this instance and may create or manage all workspaces and platform policies. Provide a reachable contact address and keep your password, passkeys, and linked identity credentials safe.",
          "Platform administrators can manage user roles, restrict email domains, or disable open signup, while workspace administrators manage invitations within their assigned workspaces. Members should only access workspaces and knowledge bases they are authorised for.",
        ],
      },
      {
        heading: "3. Acceptable use",
        body: [
          "Do not upload unlawful material, malware, or content that infringes others' rights. Do not bypass permission boundaries to reach another workspace's knowledge bases, conversations, or files. Do not run denial-of-service attacks, unauthorised penetration tests, or bulk scraping.",
          "You are responsible for the documents, conversations, and share links you create. Once a public link exists, anyone holding it can read that snapshot.",
        ],
      },
      {
        heading: "4. Your content",
        body: [
          "You retain all rights to documents you upload, conversations you hold, and text you edit. To provide indexing, retrieval, diffing, and sharing, the service processes that content on storage configured by the operator.",
          "When you share a conversation with other workspaces or as a public link, you authorise the service to show that snapshot to the selected audience until you revoke the share.",
        ],
      },
      {
        heading: "5. Open-source licence",
        body: [
          "The source is provided under the Apache License 2.0, including its patent grant and warranty disclaimer. You may copy, modify, distribute, and commercialise it while keeping copyright and licence notices.",
          "These Terms cover use of the hosted service only; distribution of the code is governed by the LICENSE file in the repository.",
        ],
      },
      {
        heading: "6. Disclaimer and liability",
        body: [
          "The service is provided as-is, without a promise of uninterrupted or error-free operation or fitness for a particular purpose. Retrieval results and model-generated text can be wrong; review important decisions yourself.",
          "To the extent permitted by law, the operator is not liable for indirect loss, data loss, or business interruption.",
        ],
      },
      {
        heading: "7. Changes and termination",
        body: [
          "The operator may update these Terms and change features. Material changes are announced on the sign-in screen or in the app. You may stop using the service and request account deletion at any time; administrators may suspend access for abuse.",
        ],
      },
    ],
    privacy: [
      {
        heading: "1. What we process",
        body: [
          "Account data: email, username, password hash, role, workspace membership, linked identity IDs, and avatar.",
          "Content data: documents you upload or edit, parsed chunks and vectors, conversation messages, attachments, and sharing settings.",
          "Operational data: session cookie, language and theme preferences, editor drafts, retrieval logs, and error diagnostics.",
        ],
      },
      {
        heading: "2. Where data lives",
        body: [
          "DeltaRAG can run locally on SQLite or connect to a PostgreSQL, object store, and vector service run by the operator. Data is not sent to the DeltaRAG maintainers.",
          "Configured model providers (for example DashScope, OpenAI-compatible endpoints, Ollama), OAuth sign-in, and SMTP email are operated by the instance owner; relevant content is sent to those providers to fulfil your request.",
        ],
      },
      {
        heading: "3. Purpose and retention",
        body: [
          "Data is used for sign-in, indexing, retrieval, chat, diffing, sharing, AI writing assistance, security, and troubleshooting.",
          "Retention is decided by the instance operator. Deleting a document archives or purges it under the incremental engine's rules; deleting a conversation removes its messages and share link; deleting an account removes its sessions.",
        ],
      },
      {
        heading: "4. Sharing and public links",
        body: [
          "Conversations are private by default. When you share one, you choose this workspace, specific other workspaces, or a fully public link.",
          "Public links can be read without signing in. Avoid placing sensitive material in publicly shared conversations; revoking a share invalidates the old link immediately.",
        ],
      },
      {
        heading: "5. Local storage and cookies",
        body: [
          "An HttpOnly session cookie keeps you signed in. Language, theme, tour progress, seen-release markers, and editor drafts live in browser storage. Clearing site data removes these preferences.",
        ],
      },
      {
        heading: "6. Security",
        body: [
          "Passwords are stored as salted hashes; model keys are encrypted in settings; workspace and resource access is checked against roles and ownership; public shares expose read-only snapshots only.",
          "No system is perfectly secure. If you find a vulnerability, report it through the repository's security channel instead of disclosing exploitable details publicly.",
        ],
      },
      {
        heading: "7. Your choices",
        body: [
          "You can view and edit your profile, export conversations, delete documents or conversations, revoke shares, and ask an administrator to delete your account. For an instance's specific retention policy, contact its operator.",
        ],
      },
    ],
  },
};

export function LegalPage({ kind }: { kind: "terms" | "privacy" }) {
  const { locale, setLocale, t } = useI18n();
  const sections = CONTENT[locale][kind];

  return (
    <div className="min-h-dvh bg-canvas text-fg">
      <header className="sticky top-0 z-10 border-b border-hairline bg-canvas/85 backdrop-blur-md">
        <div className="mx-auto flex max-w-3xl items-center justify-between gap-3 px-5 py-3">
          <Link to="/login" className="inline-flex items-center gap-2 text-sm font-medium text-fg">
            <BrandLogo className="h-6 w-6" />
            DeltaRAG
          </Link>
          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setLocale(locale === "zh" ? "en" : "zh")}
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-secondary hover:text-fg"
            >
              <Globe className="h-3.5 w-3.5" />
              {locale === "zh" ? "中文" : "EN"}
            </button>
            <Link
              to="/login"
              className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-hairline bg-card px-2.5 text-xs text-fg-secondary hover:text-fg"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              {t("legal.back")}
            </Link>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-3xl px-5 py-10">
        <div className="flex items-center gap-2">
          <Badge className="gap-1.5">
            {kind === "terms" ? <FileText className="h-3 w-3" /> : <ShieldCheck className="h-3 w-3" />}
            {kind === "terms" ? t("legal.termsTitle") : t("legal.privacyTitle")}
          </Badge>
          <span className="text-[11px] text-fg-muted">{t("legal.updated")}</span>
        </div>
        <h1 className="mt-4 text-2xl font-semibold tracking-tight">
          {kind === "terms" ? t("legal.termsTitle") : t("legal.privacyTitle")}
        </h1>
        <p className="mt-2 max-w-prose text-[13px] leading-relaxed text-fg-muted">
          {locale === "zh"
            ? "以下内容面向自托管或团队内部部署的 DeltaRAG Studio 实例，说明服务使用与数据处理的基本约定。"
            : "The text below describes the basic service and data-handling expectations for a self-hosted or team-internal DeltaRAG Studio instance."}
        </p>

        <div className="mt-8 space-y-3">
          {sections.map((section) => (
            <section key={section.heading} className="rounded-2xl border border-hairline bg-card p-5">
              <h2 className="text-sm font-semibold text-fg">{section.heading}</h2>
              <div className="mt-2 space-y-2">
                {section.body.map((paragraph) => (
                  <p key={paragraph} className="text-[13px] leading-relaxed text-fg-secondary">
                    {paragraph}
                  </p>
                ))}
              </div>
            </section>
          ))}
        </div>

        <div className="mt-8 flex flex-wrap gap-3 text-xs">
          <Link to="/legal/terms" className={kind === "terms" ? "font-medium text-fg" : "text-fg-muted hover:text-fg"}>
            {t("legal.termsTitle")}
          </Link>
          <Link to="/legal/privacy" className={kind === "privacy" ? "font-medium text-fg" : "text-fg-muted hover:text-fg"}>
            {t("legal.privacyTitle")}
          </Link>
          <span className="text-fg-muted">Apache-2.0</span>
        </div>
      </main>
    </div>
  );
}
