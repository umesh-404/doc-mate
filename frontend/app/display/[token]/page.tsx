import type { Metadata } from "next";
import { DisplayBoardScreen } from "@/components/display/DisplayBoard";

export const metadata: Metadata = { title: "Waiting room", referrer: "no-referrer" };

export default async function DisplayPage(props: { params: Promise<{ token: string }> }) {
  const { token } = await props.params;
  return <DisplayBoardScreen token={token} />;
}
