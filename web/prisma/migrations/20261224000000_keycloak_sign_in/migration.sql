-- CreateEnum
CREATE TYPE "login_state" AS ENUM ('ACTIVE', 'PENDING');

-- CreateEnum
CREATE TYPE "identity_job_kind" AS ENUM ('CREATE', 'RESET', 'TERMINATE', 'PASSWORD_CHANGED');

-- AlterTable
ALTER TABLE "users" ADD COLUMN     "keycloak_user_id" TEXT,
ADD COLUMN     "login_state" "login_state" NOT NULL DEFAULT 'ACTIVE';

-- CreateTable
CREATE TABLE "app_sessions" (
    "token_hash" TEXT NOT NULL,
    "user_id" TEXT NOT NULL,
    "keycloak_session_id" TEXT NOT NULL,
    "id_token" TEXT NOT NULL,
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "expires_at" TIMESTAMPTZ(3) NOT NULL,

    CONSTRAINT "app_sessions_pkey" PRIMARY KEY ("token_hash")
);

-- CreateTable
CREATE TABLE "identity_jobs" (
    "id" SERIAL NOT NULL,
    "user_id" TEXT NOT NULL,
    "kind" "identity_job_kind" NOT NULL,
    "keycloak_event_id" TEXT,
    "attempts" INTEGER NOT NULL DEFAULT 0,
    "next_attempt_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "last_error" TEXT,
    "created_at" TIMESTAMPTZ(3) NOT NULL DEFAULT CURRENT_TIMESTAMP,
    "completed_at" TIMESTAMPTZ(3),

    CONSTRAINT "identity_jobs_pkey" PRIMARY KEY ("id")
);

-- CreateIndex
CREATE INDEX "app_sessions_user_id_idx" ON "app_sessions"("user_id");

-- CreateIndex
CREATE INDEX "app_sessions_keycloak_session_id_idx" ON "app_sessions"("keycloak_session_id");

-- CreateIndex
CREATE INDEX "app_sessions_expires_at_idx" ON "app_sessions"("expires_at");

-- CreateIndex
CREATE UNIQUE INDEX "identity_jobs_keycloak_event_id_key" ON "identity_jobs"("keycloak_event_id");

-- CreateIndex
CREATE INDEX "identity_jobs_completed_at_next_attempt_at_idx" ON "identity_jobs"("completed_at", "next_attempt_at");

-- CreateIndex
CREATE INDEX "identity_jobs_user_id_idx" ON "identity_jobs"("user_id");

-- CreateIndex
CREATE UNIQUE INDEX "users_keycloak_user_id_key" ON "users"("keycloak_user_id");

-- AddForeignKey
ALTER TABLE "app_sessions" ADD CONSTRAINT "app_sessions_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE CASCADE ON UPDATE CASCADE;

-- AddForeignKey
ALTER TABLE "identity_jobs" ADD CONSTRAINT "identity_jobs_user_id_fkey" FOREIGN KEY ("user_id") REFERENCES "users"("id") ON DELETE RESTRICT ON UPDATE CASCADE;



-- Hand-written (ADR-0013). Everything above only adds: existing logins get
-- ACTIVE and no Keycloak id, and v1.0.x never writes the new columns.

ALTER TABLE "app_sessions" ADD CONSTRAINT "app_sessions_token_hash_chk"
  CHECK ("token_hash" ~ '^[0-9a-f]{64}$');

ALTER TABLE "app_sessions" ADD CONSTRAINT "app_sessions_expiry_chk"
  CHECK ("expires_at" > "created_at" AND "expires_at" <= "created_at" + interval '7 days');

ALTER TABLE "identity_jobs" ADD CONSTRAINT "identity_jobs_event_chk"
  CHECK (("kind" = 'PASSWORD_CHANGED') = ("keycloak_event_id" IS NOT NULL));

ALTER TABLE "identity_jobs" ADD CONSTRAINT "identity_jobs_attempts_chk"
  CHECK ("attempts" >= 0);
