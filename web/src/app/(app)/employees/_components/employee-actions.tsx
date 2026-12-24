"use client";

import { KeyRoundIcon, UserXIcon } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import type { CredentialsResult, IssuedCredentials } from "@/contracts";
import { ConfirmActionDialog } from "@/components/common/confirm-action-dialog";
import { CredentialsPanel } from "@/components/common/credentials-panel";
import {
  ActionForm,
  SubmitButton,
  useFormPending,
} from "@/components/forms/action-form";
import {
  AlertDialog,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
  AlertDialogTrigger,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { createEmployeeLoginActionSchema } from "@/lib/validation";

import {
  createEmployeeLogin,
  resetEmployeePassword,
  terminateEmployee,
} from "@/server/actions/employee";

import { UsernameField } from "./username-field";

export function TerminateEmployeeButton({
  employeeId,
  name,
  compact = false,
}: {
  employeeId: number;
  name: string;
  compact?: boolean;
}) {
  const router = useRouter();
  return (
    <ConfirmActionDialog
      triggerLabel="Terminate"
      triggerAriaLabel={`Terminate ${name}`}
      triggerIcon={compact ? undefined : <UserXIcon aria-hidden="true" />}
      triggerVariant="destructive"
      triggerSize={compact ? "sm" : "default"}
      title={`Terminate ${name}?`}
      description={
        <div className="flex flex-col gap-2 text-left">
          <p>This cannot be undone. Terminating this employee will:</p>
          <ul className="ml-4 list-disc">
            <li>block their sign-in and end their open sessions,</li>
            <li>reject their pending leave requests,</li>
            <li>hide them from the default employee list.</li>
          </ul>
          <p>Their leave and appraisal history is kept.</p>
        </div>
      }
      confirmLabel="Terminate employee"
      pendingLabel="Terminating…"
      destructive
      successMessage={`${name} was terminated.`}
      onConfirm={() => terminateEmployee({ id: employeeId })}
      onSuccess={() => router.refresh()}
    />
  );
}

/**
 * Create login or Reset password, then the one-time credentials. The
 * credentials live here, not in the dialogs, because creating a login refreshes
 * the page and swaps one dialog for the other.
 */
export function LoginActions({
  employeeId,
  name,
  hasLogin,
}: {
  employeeId: number;
  name: string;
  hasLogin: boolean;
}) {
  const [issued, setIssued] = useState<{
    credentials: IssuedCredentials;
    heading: string;
  } | null>(null);

  // Without credentials the refreshed page says that the login is not ready.
  const show = ({ credentials }: CredentialsResult, heading: string) => {
    if (credentials) setIssued({ credentials, heading });
  };

  if (issued) {
    return (
      <div className="flex w-full flex-col gap-3">
        <CredentialsPanel
          credentials={issued.credentials}
          heading={issued.heading}
        />
        <Button
          variant="outline"
          className="self-start"
          onClick={() => setIssued(null)}
        >
          Done, hide password
        </Button>
      </div>
    );
  }

  if (!hasLogin) {
    return (
      <CreateLoginDialog
        employeeId={employeeId}
        name={name}
        onCreated={(result) => show(result, "Temporary login")}
      />
    );
  }

  return (
    <ConfirmActionDialog
      triggerLabel="Reset password"
      triggerIcon={<KeyRoundIcon aria-hidden="true" />}
      triggerSize="default"
      title={`Reset password for ${name}?`}
      description="A new temporary password is generated and shown once. Their current password stops working, all their sessions are signed out, and they must choose a new password at next sign-in."
      confirmLabel="Reset password"
      pendingLabel="Resetting…"
      onConfirm={() => resetEmployeePassword({ id: employeeId })}
      onSuccess={(result) => show(result, "New temporary password")}
    />
  );
}

function CreateLoginDialog({
  employeeId,
  name,
  onCreated,
}: {
  employeeId: number;
  name: string;
  onCreated: (result: CredentialsResult) => void;
}) {
  return (
    <AlertDialog>
      <AlertDialogTrigger render={<Button variant="outline" />}>
        <KeyRoundIcon aria-hidden="true" />
        Create login
      </AlertDialogTrigger>
      <AlertDialogContent className="data-[size=default]:sm:max-w-md">
        <AlertDialogHeader>
          <AlertDialogTitle>{`Create a login for ${name}`}</AlertDialogTitle>
          <AlertDialogDescription>
            They can sign in as an employee and must choose a new password the
            first time.
          </AlertDialogDescription>
        </AlertDialogHeader>
        <ActionForm<CredentialsResult>
          aria-label="Create login"
          errorTitle="Could not create the login"
          schema={createEmployeeLoginActionSchema}
          // Not onSuccess: that never runs if the dialog is gone by then, and
          // the password can't be shown again.
          action={async (previous, formData) => {
            const result = await createEmployeeLogin(previous, formData);
            if (result.ok) onCreated(result.data);
            return result;
          }}
        >
          <input type="hidden" name="id" value={employeeId} />
          <UsernameField />
          <AlertDialogFooter>
            <CancelButton />
            <SubmitButton pendingLabel="Creating…">Create login</SubmitButton>
          </AlertDialogFooter>
        </ActionForm>
      </AlertDialogContent>
    </AlertDialog>
  );
}

function CancelButton() {
  return (
    <AlertDialogCancel size="lg" disabled={useFormPending()}>
      Cancel
    </AlertDialogCancel>
  );
}
