import type { Actor, EmployeeId, UserId } from "./common";

export const Role = {
  HR_ADMIN: "HR_ADMIN",
  EMPLOYEE: "EMPLOYEE",
} as const;
export type Role = (typeof Role)[keyof typeof Role];

export interface SessionUser {
  userId: UserId;
  employeeId: EmployeeId | null;
  username: string;
  displayName: string;
  role: Role;
}

export interface Session {
  user: SessionUser;
  expires: string;
}

export type AuthFailure = "UNAUTHENTICATED" | "FORBIDDEN";

export interface AuthErrorShape {
  readonly name: "AuthError";
  readonly code: AuthFailure;
  readonly message: string;
}

export interface RequireOptions {
  onFail?: "throw" | "redirect";
}

export interface AuthApi {
  getSession(): Promise<Session | null>;

  requireSession(options?: RequireOptions): Promise<Session>;

  requireRole(
    role: Role | readonly Role[],
    options?: RequireOptions,
  ): Promise<Session>;
}

export interface IssuedCredentials {
  username: string;
  temporaryPassword: string;
}

export interface CreateLoginAccountInput {
  employeeId: EmployeeId;
  username: string;
  displayName: string;
  email?: string | null;
  role: Role;
}

/** For the create-admin CLI only. `actor` null means the system. */
export interface AccountAdminApi {
  createLoginAccount<Tx>(
    tx: Tx,
    actor: Actor | null,
    input: CreateLoginAccountInput,
  ): Promise<{ userId: UserId; credentials: IssuedCredentials }>;
}
