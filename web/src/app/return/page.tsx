import { Suspense } from "react";
import { DemoBankReturnClient } from "@/components/demo-bank/return-client";

export default function ReturnPage() {
  return (
    <Suspense fallback={null}>
      <DemoBankReturnClient />
    </Suspense>
  );
}
