import { Suspense } from "react";
import { notFound } from "next/navigation";
import { DemoBankReturnClient } from "@/components/demo-bank/return-client";
import { isDemoBankEnabled } from "@/lib/demo-bank/config";

export const dynamic = "force-dynamic";

export default function ReturnPage() {
  if (!isDemoBankEnabled()) notFound();
  return (
    <Suspense fallback={null}>
      <DemoBankReturnClient />
    </Suspense>
  );
}
