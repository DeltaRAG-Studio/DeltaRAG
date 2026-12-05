import type { ChatConversation } from "@/api/types";

export function groupConversationsByTime(
  conversations: ChatConversation[],
  labels: { today: string; prev7: string; earlier: string },
): { label: string; items: ChatConversation[] }[] {
  const now = new Date();
  const startOfToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const sevenDaysAgo = startOfToday - 7 * 86_400_000;
  const today: ChatConversation[] = [];
  const prev7: ChatConversation[] = [];
  const earlier: ChatConversation[] = [];

  for (const conv of conversations) {
    const ts = Date.parse(conv.updated_at || conv.created_at || "");
    if (!Number.isNaN(ts) && ts >= startOfToday) {
      today.push(conv);
    } else if (!Number.isNaN(ts) && ts >= sevenDaysAgo) {
      prev7.push(conv);
    } else {
      earlier.push(conv);
    }
  }

  return [
    { label: labels.today, items: today },
    { label: labels.prev7, items: prev7 },
    { label: labels.earlier, items: earlier },
  ].filter((group) => group.items.length > 0);
}
