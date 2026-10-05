import Console from "../../components/console";

export default async function Page({ params }: { params: Promise<{ route?: string[] }> }) {
  const { route = [] } = await params;
  return <Console route={route} />;
}
