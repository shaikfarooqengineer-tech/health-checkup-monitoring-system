import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import VitalsGrid from "../components/VitalsGrid";
import EcgWaveformPanel from "../components/EcgWaveformPanel";
import Spo2PlethChart from "../components/Spo2PlethChart";

// Mock VitalCard to prevent issues with nested components or lucide icons in static rendering
jest.mock("../components/VitalCard", () => {
  return function DummyVitalCard({ label, value, unit, subLabel, badgeText }) {
    const React = require("react");
    const labelStr = React.isValidElement(label) ? "REACT_ELEMENT" : String(label);
    return (
      <div className="vital-card-mock" data-label={labelStr} data-badge={badgeText}>
        <div className="label-container">{label}</div>
        <span className="value">{value}</span>
        <span className="unit">{unit}</span>
        <span className="sub-label">{subLabel}</span>
        <span className="badge">{badgeText}</span>
      </div>
    );
  };
});

describe("Phase 5 Revised Tab-Based Multi-Device Monitor Test Suite", () => {

  // Test 1: Single-Device SM Only Layout
  test("1. Single-Device Sleep Monitor Tab Gating & Data Isolation", () => {
    const props = {
      deviceType: "sleep_monitor",
      telemetry: {
        hr: 72,
        rr: 16,
        sleeping: true,
        human_detected: true,
        sleep_quality: 0.90,
        sg: "Deep",
        di: 1.1,
        lux: 15,
        temp: 21.5
      },
      devices: {
        sleep_monitor: { device_id: "SM-123", device_type: "sleep_monitor" }
      }
    };

    const html = renderToStaticMarkup(<VitalsGrid {...props} />);

    // Assert sleep monitor cards render
    expect(html).toContain("Heart Rate");
    expect(html).toContain("Respiration");
    expect(html).toContain("Sleep / Presence");
    expect(html).toContain("Room Environment");

    // Assert specific resolved values
    expect(html).toContain("72");
    expect(html).toContain("16");
    expect(html).toContain("Asleep");
    expect(html).toContain("Stage: Deep");
    expect(html).toContain("Dist: 1.1m");
    expect(html).toContain("15 lx");
    expect(html).toContain("21.5°C");

    // Assert strict data isolation (excluded BM vitals)
    expect(html).not.toContain("SpO2");
    expect(html).not.toContain("Blood Pressure");
    expect(html).not.toContain("NEWS2 Score");

    // Assert ECG/Pleth waveforms return null when activeTab is not BM
    const ecgHtml = renderToStaticMarkup(<EcgWaveformPanel waveHistory={[120, 122]} isOnline={true} activeTab="sleep_monitor" />);
    const spo2Html = renderToStaticMarkup(<Spo2PlethChart waveHistory={[80, 82]} isOnline={true} activeTab="sleep_monitor" />);
    expect(ecgHtml).toBe("");
    expect(spo2Html).toBe("");
  });

  // Test 2: Single-Device BM Only Layout
  test("2. Single-Device Berry Wearable Tab Gating & Data Isolation", () => {
    const props = {
      deviceType: "BM",
      telemetry: {
        hr: 85,
        rr: 18,
        sys: 122,
        dia: 82,
        mean_bp: 95,
        spo2: 99,
        temp: 37.2,
        news2_score: 4,
        news2_band: "Medium",
        cardiac_risk_label: "Normal Rhythm",
        cardiac_risk_probability: 0.98
      },
      devices: {
        BM: { device_id: "BM-999", device_type: "BM" }
      }
    };

    const html = renderToStaticMarkup(<VitalsGrid {...props} />);

    // Assert BM vital cards render
    expect(html).toContain("Heart Rate");
    expect(html).toContain("Respiration"); // Sourced from BM rr
    expect(html).toContain("SpO2");
    expect(html).toContain("Blood Pressure");
    expect(html).toContain("Temperature");
    expect(html).toContain("NEWS2 Score");

    // Assert specific resolved values
    expect(html).toContain("85");
    expect(html).toContain("18");
    expect(html).toContain("99");
    expect(html).toContain("122/82");
    expect(html).toContain("MAP: 95 mmHg");
    expect(html).toContain("37.2");
    expect(html).toContain("Medium Risk");
    expect(html).toContain("Rhythm: Normal Rhythm (98%)");

    // Assert strict data isolation (excluded SM cards)
    expect(html).not.toContain("Sleep / Presence");
    expect(html).not.toContain("Room Environment");

    // Assert waveforms render on activeTab = BM
    const ecgHtml = renderToStaticMarkup(<EcgWaveformPanel waveHistory={[120, 122]} isOnline={true} activeTab="BM" />);
    const spo2Html = renderToStaticMarkup(<Spo2PlethChart waveHistory={[80, 82]} isOnline={true} activeTab="BM" />);
    expect(ecgHtml).not.toBe("");
    expect(spo2Html).not.toBe("");
  });

  // Test 3: Dual-Device Tab view rendering check
  test("3. Dual-Device Source Tag rendering under active tab", () => {
    const smProps = {
      deviceType: "sleep_monitor",
      telemetry: { hr: 75, rr: 15 },
      devices: {
        sleep_monitor: { device_id: "SM-123", device_type: "sleep_monitor" },
        BM: { device_id: "BM-999", device_type: "BM" }
      }
    };

    const html = renderToStaticMarkup(<VitalsGrid {...smProps} />);
    
    // Assert source tags [Sleep Monitor] render when isDual = true
    expect(html).toContain("Sleep Monitor");
  });

});
