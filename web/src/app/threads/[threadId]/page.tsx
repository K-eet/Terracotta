export default function ThreadPage({
  params,
}: {
  params: Promise<{ threadId: string }>;
}) {
  void params;
  return (
    <>
      <h1>Thread review</h1>
      <p>Thread evidence and draft review are not implemented yet.</p>
    </>
  );
}
