import { redirect } from "next/navigation";
import { getServerUser } from "@/lib/server/session";
import { homeFor } from "@/lib/session-home";

export default async function Home() {
  const user = await getServerUser();
  if (user && user !== "unknown") redirect(homeFor(user.role));
  if (user === "unknown") redirect("/login?resume=1");
  redirect("/login");
}
