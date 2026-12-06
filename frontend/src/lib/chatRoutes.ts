export function conversationPath(conversationId: string) {
  return `/chat/${encodeURIComponent(conversationId)}`;
}
