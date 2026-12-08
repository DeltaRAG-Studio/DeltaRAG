import type { MessageKey } from "../../messages";
import { jaAccess } from "./access";
import { jaAccount } from "./account";
import { jaChat } from "./chat";
import { jaContent } from "./content";
import { jaExplore } from "./explore";
import { jaMeasure } from "./measure";
import { jaPlatform } from "./platform";
import { jaSettings } from "./settings";
import { jaShell } from "./shell";

export const ja = {
  ...jaAccess,
  ...jaShell,
  ...jaExplore,
  ...jaSettings,
  ...jaChat,
  ...jaAccount,
  ...jaContent,
  ...jaMeasure,
  ...jaPlatform,
} satisfies Record<MessageKey, string>;
