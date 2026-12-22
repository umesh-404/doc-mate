import { VerifyScreen } from "@/components/screens/VerifyView";

export default async function VerifyPage(props: { params: Promise<{ docId: string }> }) {
  const { docId } = await props.params;
  return <VerifyScreen documentId={docId} />;
}
