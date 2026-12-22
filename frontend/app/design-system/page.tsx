import { notFound } from "next/navigation";
import { DesignSystem } from "./DesignSystem";

export const metadata = { title: "Design system" };

/** Development only: the proxy also rewrites this route away in production. */
export default function DesignSystemPage() {
  if (process.env.NODE_ENV === "production") notFound();
  return <DesignSystem />;
}
