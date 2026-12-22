import { SnapshotScreen } from "@/components/clinical/SnapshotScreen";

export default async function DoctorPatient(props: { params: Promise<{ id: string }> }) {
  const { id } = await props.params;
  return <SnapshotScreen id={id} />;
}
