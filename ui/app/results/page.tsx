import { Results } from "@/components/results";
import { loadInfra, loadProfiles } from "@/lib/results";

export default async function Page() {
  const [profiles, infra] = await Promise.all([loadProfiles(), loadInfra()]);
  return <Results profiles={profiles} infra={infra} />;
}
