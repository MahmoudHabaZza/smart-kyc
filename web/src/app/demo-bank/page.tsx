import { notFound } from "next/navigation";
import { DemoBankHome } from "@/components/demo-bank/home";
import { isDemoBankEnabled } from "@/lib/demo-bank/config";

export const dynamic = "force-dynamic";

export default function DemoBankPage() {
  if (!isDemoBankEnabled()) notFound();
  return <DemoBankHome />;
}
