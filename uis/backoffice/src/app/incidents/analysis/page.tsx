import IncidentAnalysisPanel from "@/components/IncidentAnalysisPanel";

export const metadata = { title: "Incident analysis · HealthCore" };

export default function IncidentAnalysisPage() {
  return (
    <main>
      <header className="page-header">
        <div>
          <h1>Incident analysis</h1>
          <p>Upload the patient incidents CSV to validate it and see the summary. Patient data is never shown.</p>
        </div>
      </header>
      <IncidentAnalysisPanel />
    </main>
  );
}
