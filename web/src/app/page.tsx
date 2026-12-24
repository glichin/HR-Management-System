import { redirect } from "next/navigation";

import { getSession } from "@/auth";
import { DASHBOARD_PATH, LOGIN_PATH } from "@/auth/paths";

export default async function Home() {
  redirect((await getSession()) ? DASHBOARD_PATH : LOGIN_PATH);
}
