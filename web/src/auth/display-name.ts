import "server-only";

import type { Actor, UserId } from "@/contracts";
import { recordAudit } from "@/server/audit/record";
import type { TxClient } from "./db";
import { AuthServiceError } from "./errors";

export const DISPLAY_NAME_MAX_LENGTH = 200;

export function normaliseDisplayName(name: unknown): string {
  const trimmed =
    typeof name === "string" ? name.replace(/\s+/g, " ").trim() : "";
  if (!trimmed) {
    throw new AuthServiceError("VALIDATION", "Display name is required.", {
      name: ["Display name is required."],
    });
  }
  if (trimmed.length > DISPLAY_NAME_MAX_LENGTH) {
    throw new AuthServiceError("VALIDATION", "Display name is too long.", {
      name: [`Use at most ${DISPLAY_NAME_MAX_LENGTH} characters.`],
    });
  }
  if (/[\u0000-\u001f\u007f]/.test(trimmed)) {
    throw new AuthServiceError("VALIDATION", "Display name is invalid.", {
      name: ["Display name contains invalid characters."],
    });
  }
  return trimmed;
}

/** Used by the CSV import. The API does the same when HR edits an employee. */
export async function updateDisplayName<Tx>(
  txArg: Tx,
  actor: Actor | null,
  userId: UserId,
  name: string,
): Promise<void> {
  const tx = txArg as TxClient;
  const displayName = normaliseDisplayName(name);
  const before = await tx.user.findUnique({
    where: { id: userId },
    select: { name: true },
  });
  if (!before) {
    throw new AuthServiceError("NOT_FOUND", "Login account not found.");
  }
  const { count } = await tx.user.updateMany({
    where: { id: userId },
    data: { name: displayName },
  });
  if (count === 0) {
    throw new AuthServiceError("NOT_FOUND", "Login account not found.");
  }
  await recordAudit(tx, {
    actor,
    action: "UPDATE",
    target: { type: "ACCOUNT", id: userId },
    before,
    after: { name: displayName },
  });
}
