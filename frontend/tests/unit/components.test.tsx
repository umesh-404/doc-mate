import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { IdentityBar } from "@/components/clinical/IdentityBar";
import { LabTable, LabTile } from "@/components/clinical/LabCharts";
import { CitationChip } from "@/components/clinical/CitationChip";
import { SourceContext, SourceViewerProvider, type SourceRequest } from "@/components/clinical/SourceViewer";
import { Field, Input } from "@/components/ui/Field";
import { Segmented } from "@/components/ui/Segmented";
import { StatusTag } from "@/components/ui/StatusTag";
import type { ClinicalItem, Patient } from "@/lib/api/types";
import { buildLabSeries } from "@/lib/labs/parse";
import { renderUi } from "./render";

const items: ClinicalItem[] = [
  { id: "1", kind: "observation", label: "HbA1c", value: "7.1", unit: "%", date: "2026-06-12", verified: true, source_document_id: "d1" },
  { id: "2", kind: "observation", label: "HbA1c", value: "8.2", unit: "%", date: "2026-12-04", verified: false, source_document_id: "d2" },
];
const cite = (id: string) => ({ document_id: id, label: `Lab report ${id}` });

describe("Field", () => {
  it("is not announced invalid until an error is shown, then describes it", () => {
    const { rerender } = renderUi(
      <Field label="Full name" required>
        <Input />
      </Field>,
    );
    const input = screen.getByRole("textbox", { name: /Full name/ });
    expect(input).toHaveAttribute("aria-invalid", "false");
    rerender(
      <Field label="Full name" required error="Enter the patient's name.">
        <Input />
      </Field>,
    );
    expect(screen.getByRole("textbox")).toHaveAttribute("aria-invalid", "true");
    expect(screen.getByRole("textbox")).toHaveAccessibleDescription(/Enter the patient's name/);
  });
});

describe("Segmented (sex)", () => {
  it("has no preselected option", async () => {
    renderUi(
      <Field label="Sex" required>
        <Segmented value={null} onValueChange={() => {}} options={[{ value: "F", label: "Female" }, { value: "M", label: "Male" }]} />
      </Field>,
    );
    for (const radio of screen.getAllByRole("radio")) expect(radio).not.toBeChecked();
  });
});

describe("StatusTag", () => {
  it("carries a word, not only colour", () => {
    renderUi(<StatusTag tone="critical">Critical</StatusTag>);
    expect(screen.getByText("Critical").closest("[data-status]")).toHaveAttribute("data-status", "critical");
  });
});

describe("lab tile and table", () => {
  const series = buildLabSeries(items).series[0]!;

  it("shows the latest value, an H flag in words, the movement and a source", () => {
    renderUi(
      <SourceViewerProvider>
        <LabTile series={series} selected={false} onSelect={() => {}} citationFor={cite} />
      </SourceViewerProvider>,
    );
    expect(screen.getByText("8.2")).toBeInTheDocument();
    expect(screen.getByText("High")).toBeInTheDocument();
    expect(screen.getByText(/Moving away from range/)).toBeInTheDocument();
    expect(screen.getByText(/Not verified/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Open source: Lab report d2/ })).toBeInTheDocument();
  });

  it("lists every point newest first in the table view", () => {
    renderUi(
      <SourceViewerProvider>
        <LabTable series={series} citationFor={cite} />
      </SourceViewerProvider>,
    );
    const rows = screen.getAllByRole("row").slice(1);
    expect(rows[0]).toHaveTextContent("04 Dec 2026");
    expect(rows[1]).toHaveTextContent("12 Jun 2026");
  });

  it("opens the source viewer from a citation chip", async () => {
    renderUi(
      <SourceViewerProvider>
        <LabTable series={series} citationFor={cite} />
      </SourceViewerProvider>,
    );
    await userEvent.click(screen.getAllByRole("button", { name: /Open source/ })[0]!);
    expect(await screen.findByRole("dialog")).toBeInTheDocument();
  });
});

describe("summary citation chip", () => {
  it("passes the citation's page, box and verbatim quote to the source viewer", async () => {
    const opened: SourceRequest[] = [];
    renderUi(
      <SourceContext.Provider value={(r) => opened.push(r)}>
        <CitationChip
          citation={{ document_id: "d2", label: "Lab report", page: 2, bbox: [0.1, 0.2, 0.5, 0.25], quote: "HbA1c 8.2 %" }}
          quote="HbA1c 8.2% (Dec 2026)"
        />
      </SourceContext.Provider>,
    );
    await userEvent.click(screen.getByRole("button", { name: /Open source: Lab report/ }));
    expect(opened).toHaveLength(1);
    expect(opened[0]!.citation).toMatchObject({ page: 2, bbox: [0.1, 0.2, 0.5, 0.25] });
    expect(opened[0]!.quote).toBe("HbA1c 8.2 %");
  });

  it("falls back to the line text when the citation has no quote", async () => {
    const opened: SourceRequest[] = [];
    renderUi(
      <SourceContext.Provider value={(r) => opened.push(r)}>
        <CitationChip citation={{ document_id: "d2", label: "Lab report" }} quote="Metformin 500 mg" />
      </SourceContext.Provider>,
    );
    await userEvent.click(screen.getByRole("button", { name: /Open source/ }));
    expect(opened[0]!.quote).toBe("Metformin 500 mg");
  });
});

describe("IdentityBar", () => {
  const patient: Patient = { id: "4f2a91c0-0000", full_name: "Lakshmi Narayanan", age: 54, sex: "F", preferred_language: "ta", created_at: "2026-01-01" };

  it("warns when allergies are not recorded", () => {
    renderUi(<IdentityBar patient={patient} allergies={{ kind: "unknown" }} />);
    expect(screen.getByText("Allergies not recorded")).toBeInTheDocument();
  });

  it("shows NKDA distinctly from not recorded", () => {
    renderUi(<IdentityBar patient={patient} allergies={{ kind: "nkda", documentId: null }} />);
    expect(screen.getByText("No known drug allergies")).toBeInTheDocument();
    expect(screen.queryByText("Allergies not recorded")).not.toBeInTheDocument();
  });

  it("pins listed allergies with the patient's identifiers", () => {
    renderUi(
      <IdentityBar
        patient={patient}
        allergies={{ kind: "listed", allergies: [{ label: "Penicillin", verified: true, documentId: "d1" }] }}
      />,
    );
    expect(screen.getByRole("heading", { name: "Lakshmi Narayanan" })).toBeInTheDocument();
    expect(screen.getByText("Penicillin")).toBeInTheDocument();
    expect(screen.getByText("4F2A91C0")).toBeInTheDocument();
    expect(screen.getByText("54 y · F")).toBeInTheDocument();
  });
});
