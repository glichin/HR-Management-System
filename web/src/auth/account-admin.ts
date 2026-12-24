import "server-only";

import { randomUUID } from "node:crypto";
import {
  USERNAME_PATTERN,
  type AccountAdminApi,
  type Actor,
  type CreateLoginAccountInput,
  type IssuedCredentials,
  type UserId,
} from "@/contracts";
import { Prisma } from "@/generated/prisma/client";
import {
  AUDIT_SECRET_AFTER,
  AUDIT_SECRET_BEFORE,
  recordAudit,
  type AuditSnapshot,
} from "@/server/audit/record";
import type { TxClient } from "./db";
import { AuthServiceError } from "./errors";
import {
  checkPasswordPolicy,
  generateTemporaryPassword,
  hashPassword,
} from "./password";

export const PLACEHOLDER_EMAIL_DOMAIN = "users.invalid";
const USERNAME_RE = new RegExp(USERNAME_PATTERN);
const EMAIL_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;

function asTx(tx: unknown): TxClient {
  return tx as TxClient;
}

const accountAuditSelect = {
  username: true,
  name: true,
  email: true,
  role: true,
  employeeId: true,
  mustChangePassword: true,
  disabledAt: true,
} as const satisfies Prisma.UserSelect;

function accountSnapshot(
  tx: TxClient,
  userId: UserId,
): Promise<AuditSnapshot | null> {
  return tx.user.findUnique({
    where: { id: userId },
    select: accountAuditSelect,
  });
}

function accountTarget(userId: UserId) {
  return { type: "ACCOUNT", id: userId } as const;
}

function normaliseUsername(raw: string): string {
  return raw.trim().toLowerCase();
}

function placeholderEmail(username: string): string {
  return `${username}@${PLACEHOLDER_EMAIL_DOMAIN}`;
}

function isUniqueViolation(err: unknown, field: string): boolean {
  if (!(err instanceof Prisma.PrismaClientKnownRequestError)) return false;
  if (err.code !== "P2002") return false;
  const target = JSON.stringify(err.meta ?? {});
  return target.includes(field);
}

async function chooseEmail(
  tx: TxClient,
  username: string,
  email: string | null | undefined,
): Promise<{ email: string; emailIsPlaceholder: boolean }> {
  const candidate = email?.trim().toLowerCase() ?? "";
  if (
    candidate &&
    EMAIL_RE.test(candidate) &&
    !candidate.endsWith(`@${PLACEHOLDER_EMAIL_DOMAIN}`)
  ) {
    const taken = await tx.user.findFirst({
      where: { email: { equals: candidate, mode: "insensitive" } },
      select: { id: true },
    });
    if (!taken) return { email: candidate, emailIsPlaceholder: false };
  }
  return { email: placeholderEmail(username), emailIsPlaceholder: true };
}

async function createLoginAccount<Tx>(
  txArg: Tx,
  actor: Actor | null,
  input: CreateLoginAccountInput,
): Promise<{ userId: UserId; credentials: IssuedCredentials }> {
  const tx = asTx(txArg);
  const username = normaliseUsername(input.username);
  if (!USERNAME_RE.test(username)) {
    throw new AuthServiceError("VALIDATION", "Username is invalid.", {
      username: [
        "Use 3-30 characters: lower-case letters, digits, dots and underscores.",
      ],
    });
  }
  const conflict = () =>
    new AuthServiceError("CONFLICT", "That username is already taken.", {
      username: ["That username is already taken."],
    });

  const existing = await tx.user.findUnique({
    where: { username },
    select: { id: true },
  });
  if (existing) throw conflict();

  const { email, emailIsPlaceholder } = await chooseEmail(
    tx,
    username,
    input.email,
  );
  const temporaryPassword = generateTemporaryPassword();
  const passwordHash = await hashPassword(temporaryPassword);
  const userId = randomUUID();

  try {
    await tx.user.create({
      data: {
        id: userId,
        name: input.displayName.trim() || username,
        email,
        emailIsPlaceholder,
        emailVerified: false,
        username,
        displayUsername: input.username.trim(),
        role: input.role,
        mustChangePassword: true,
        employeeId: input.employeeId,
      },
    });
  } catch (err) {
    if (isUniqueViolation(err, "username")) throw conflict();
    throw err;
  }
  await tx.account.create({
    data: {
      id: randomUUID(),
      accountId: userId,
      providerId: "credential",
      userId,
      password: passwordHash,
    },
  });
  await recordAudit(tx, {
    actor,
    action: "CREATE",
    target: accountTarget(userId),
    before: null,
    after: await accountSnapshot(tx, userId),
  });

  return { userId, credentials: { username, temporaryPassword } };
}

export async function setInitialPassword<Tx>(
  txArg: Tx,
  actor: Actor | null,
  userId: UserId,
  password: string,
): Promise<void> {
  const tx = asTx(txArg);
  const user = await tx.user.findUnique({
    where: { id: userId },
    select: { username: true, mustChangePassword: true },
  });
  if (!user)
    throw new AuthServiceError("NOT_FOUND", "Login account not found.");
  const policy = checkPasswordPolicy({
    newPassword: password,
    confirmPassword: password,
    username: user.username,
  });
  if (policy) {
    throw new AuthServiceError(
      "VALIDATION",
      policy.newPassword?.join(" ") ?? "The password is not acceptable.",
      { password: policy.newPassword ?? [] },
    );
  }
  const { count } = await tx.account.updateMany({
    where: { userId, providerId: "credential" },
    data: { password: await hashPassword(password) },
  });
  if (count !== 1) {
    throw new AuthServiceError("NOT_FOUND", "Login account has no password.");
  }
  await tx.user.update({
    where: { id: userId },
    data: { mustChangePassword: false },
  });
  await recordAudit(tx, {
    actor,
    action: "UPDATE",
    target: accountTarget(userId),
    before: {
      mustChangePassword: user.mustChangePassword,
      password: AUDIT_SECRET_BEFORE,
    },
    after: { mustChangePassword: false, password: AUDIT_SECRET_AFTER },
  });
}

export const accountAdmin: AccountAdminApi = { createLoginAccount };
