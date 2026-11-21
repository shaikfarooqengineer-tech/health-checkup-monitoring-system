# FRONTEND CODEBASE KNOWLEDGE

## Medical Waveform Rendering Completion (2026-11-15)

- Follow-up morphology correction added `waveformSignalProcessor.js`: payload diagnostics, explicit `raw_adc` versus `processed` mode, raw ADC normalization, conservative SpO2 baseline/AC extraction, moving-average smoothing, and outlier suppression.
- The renderer now plots every sample due at the configured sample rate and maps each sample to its own spatial position instead of drawing only the latest sample per RAF frame.

- Waveform channels are normalized before rendering with `sample_rate_hz`, `adc_resolution_bits`, `gain`, `freeze_threshold_ms`, polarity, vertical scale, and freshness age. Missing metadata uses explicit channel defaults and emits `[WF-WARN]` diagnostics.
- `WaveformRingBuffer` supports reusable `consumeInto()` reads, NaN gap sentinels, overflow accounting, and keeps waveform samples outside React state.
- `MedicalWaveformRenderer` now uses hardware-aware ADC midpoint/gain normalization, continuous time-based spatial cursor movement, baseline rendering during empty queues, localized erase-beam wrap-around, lead/probe-off states, stale freeze mode, high-DPI scaling, and guarded error shutdown.
- ECG and SpO2 panels use custom memo comparison and renderer-side buffer polling so sample arrival does not drive component renders. React updates remain limited to metadata, signal state, tab, and renderer error changes.
- Added focused unit coverage for ring-buffer reuse/overflow, NaN gaps, ADC midpoint/gain/polarity, and catastrophic input rejection.

## Waveform Renderer Update (2026-11-13)

- `useTelemetryProcessor` now keeps ECG and SpO2 samples in persistent `WaveformRingBuffer` instances rather than React state arrays. The processor validates `sequence_start`/`sequence_end`, injects `NaN` sentinels for missing samples, and exposes `ecgBuffer`, `spo2Buffer`, `isLeadOff`, and `isProbeOff`.
- `MedicalWaveformRenderer` uses preallocated `Float32Array` FIFO storage, device-pixel-ratio-aware canvas sizing, erase/draw sweep rendering, NaN line breaks, tab-gated animation, and guarded error callbacks.
- `EcgWaveformPanel` and `Spo2PlethChart` consume buffer deltas, start/stop RAF only for the BM tab, and are protected by `WaveformErrorBoundary`.
- `wfLogger` provides structured `[WF-INFO]`, `[WF-WARN]`, and `[WF-ERR]` diagnostics for filtering in browser console output.

- **Title**: FRONTEND CODEBASE KNOWLEDGE
- **Generated From**: Deep analysis of `c:\olt-innovation-team-portal\health-check-up-monitoring-system\frontend`
- **Analysis Status**: Complete / Fully Verified
- **Frontend Directory**: `c:\olt-innovation-team-portal\health-check-up-monitoring-system\frontend`
- **Primary Technologies**: React 19, JavaScript (ES6+), React Router v7, Tailwind CSS v3, Recharts v3, Radix UI Primitives, Lucide React, Sonner, React Hook Form + Zod, Native WebSocket + HTTP Polling Fallback
- **Architecture**: Modular React SPA organized into feature slices (`patientMonitor`), central role-based state context (`AuthContext`), declarative layout wrappers (`AdminLayout`, `PatientLayout`), and custom hooks for real-time telemetry processing (`useConnectionManager`, `useTelemetryProcessor`).
- **Build Tool**: CRACO (`@craco/craco` v7.1.0) overriding Create React App (`react-scripts` v5.0.1) with `@` path aliases.
- **Last Analysis Date**: 2026-08-23

---

## 1. Executive Summary

The frontend repository of the **Health Check-Up Monitoring System (VitalSync)** is a real-time clinical monitoring and administrative web application designed for hospitals, healthcare providers, and patients. It streams live physiological telemetry (heart rate, respiration rate, SpO2, blood pressure, temperature, sleep quality, and room environmental telemetry) directly to clinical dashboards and patient-facing views using WebSocket connections backed by automatic HTTP polling fallbacks.

The architecture strictly separates concerns between:
1. **Global Auth & Role State**: Centrally managed via [`AuthContext.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/context/AuthContext.js) and derived via [`usePermissions.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/hooks/usePermissions.js).
2. **Real-time Telemetry Pipeline**: Custom hooks [`useConnectionManager.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/hooks/useConnectionManager.js) (transport layer) and [`useTelemetryProcessor.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/hooks/useTelemetryProcessor.js) (data layer).
3. **Visualization & UI**: Modular Recharts components and Radix UI accessible primitives styled with Tailwind CSS.

---

## 2. Frontend Scope & Purpose

### Primary Responsibilities
- Render role-specific management portals for **Superadmin**, **Hospital Admin**, **Staff**, and **Patient** personas.
- Consume and render real-time WebSocket telemetry streams from IoT sensors attached to patients.
- Fall back gracefully to HTTP polling (`/api/dashboard-stream`) when WebSockets are unavailable or blocked by network proxies.
- Process physiological alert flags (`hh`, `aa`, `fl`, `bx`, `im`, `dt`, `mp`, `di`) and display alert histories.
- Manage hospital, user, patient, and IoT device assignments with client-side role enforcement.

---

## 3. Frontend Repository Structure

```
c:\olt-innovation-team-portal\health-check-up-monitoring-system\frontend
├── .env                              # Development env (REACT_APP_BACKEND_URL=http://localhost:8000)
├── .env.production                   # Production env (REACT_APP_BACKEND_URL, polling & retry limits)
├── components.json                   # shadcn/ui configuration file
├── craco.config.js                   # CRACO config setting up `@/` alias pointing to `src/`
├── package.json                      # Dependency definitions and scripts
├── postcss.config.js                 # PostCSS configuration for Tailwind CSS & Autoprefixer
├── tailwind.config.js                # Tailwind theme extensions, CSS variables, animations
├── vercel.json                       # Vercel deployment routes and SPA fallback rewrites
└── src/
    ├── App.js                        # Root Router and layout orchestrator
    ├── App.css                       # Global styles
    ├── index.js                      # React 19 root mounting file
    ├── index.css                     # Base Tailwind directives & Radix HSL variables
    ├── components/
    │   ├── ProtectedRoute.js         # Role-based route guard
    │   ├── RoleHome.js               # Dynamic homepage redirector based on user role
    │   ├── Sidebar.js                # Main administrative navigation sidebar
    │   └── ui/                       # Reusable UI component primitives (shadcn/Radix)
    │       ├── button.jsx, card.jsx, dialog.jsx, input.jsx, table.jsx, sonner.jsx, ...
    ├── constants/
    │   └── roles.js                  # Single source of truth for ROLES, PERMISSIONS, NAV_ITEMS
    ├── context/
    │   └── AuthContext.js            # Global Auth Provider (`user`, `token`, `logout`, `saveToken`)
    ├── features/
    │   └── patientMonitor/           # Dedicated Patient Monitor Feature Slice
    │       ├── components/           # Vitals grid, charts, alert panel, room status, device status
    │       │   ├── ActivityCard.jsx, AlertPanel.jsx, ConnectionBadge.jsx, DeviceCard.jsx,
    │       │   │   FooterBar.jsx, HrChartPanel.jsx, PageHeader.jsx, RoomStatusCard.jsx,
    │       │   │   RrChartPanel.jsx, SleepCard.jsx, VitalCard.jsx, VitalsGrid.jsx
    │       ├── hooks/                # Telemetry connection and data processing hooks
    │       │   ├── useConnectionManager.js
    │       │   └── useTelemetryProcessor.js
    │       ├── utils/
    │       │   └── docHelpers.js     # Alert thresholds, signal math, calculation helpers
    │       └── validation/
    │           └── telemetrySchema.js# Zod schema validation for telemetry packets
    ├── hooks/
    │   ├── use-toast.js              # Toast state manager
    │   └── usePermissions.js         # Permission checking helper derived from AuthContext
    ├── layouts/
    │   ├── AdminLayout.js            # Responsive admin shell with collapsable sidebar
    │   └── PatientLayout.js          # Lightweight patient top-bar shell
    ├── lib/
    │   └── utils.js                  # Tailwind class merge helper (`cn()`)
    ├── pages/
    │   ├── AuthCallback.js           # Handles hash-based OAuth session fragments
    │   ├── Dashboard.js              # Multi-role administrative telemetry overview
    │   ├── Devices.js                # IoT hardware inventory and patient mapping page
    │   ├── HospitalManagement.js     # Superadmin hospital CRUD operations
    │   ├── Login.js                  # OAuth / Google login interface
    │   ├── NewLogin.js               # Password & Token reset login interface
    │   ├── PatientList.js            # Patient directory and assignment modal
    │   ├── PatientMonitor.js         # Detailed live patient monitoring view
    │   ├── PatientView.js            # Simplified patient dashboard view
    │   ├── Register.js               # Initial admin bootstrap registration form
    │   ├── Unauthorized.js           # 403 Access Denied fallback page
    │   ├── UserManagement.js         # User creation, role management, hospital scoping
    │   └── dashboards/               # Sub-dashboards for specific roles
    │       ├── HospitalAdminDashboard.js
    │       ├── StaffDashboard.js
    │       └── SuperAdminDashboard.js
    └── utils/
        ├── authFetch.js              # Fetch wrapper injecting `Authorization: Bearer <token>`
        └── validation.js             # Form validation utilities
```

## Phase 7 Execution: Frontend Zod Schemas & State Processor (v2.0.0 Clean Break)
- **Strict Nested Zod Schemas**: Refactored `BerryDeviceSchema` in `telemetrySchema.js` to enforce the v2.0.0 Clean Break. Removed all legacy flat fields (`hr`, `rr`, `news2_score`, `ecg_wave_batch`) and replaced them with strictly typed nested sub-schemas (`VitalsMetricsSchema`, `WaveformChannelSchema`, `ClinicalDataSchema`).
- **Waveform State Elimination**: Removed `ecgWaveHistory` and `spo2WaveHistory` from `useState` in `useTelemetryProcessor.js`. High-frequency waveform arrays are now passed directly on `liveDoc.devices.BM.waveforms` for Canvas components to consume via `useRef`, preventing React re-render UI freezing.
- **Defensive Chart History Extraction**: Updated `hrHistory` and `rrHistory` accumulation logic to use defensive fallbacks (`newDoc.hr ?? newDoc.devices?.BM?.vitals?.hr`), ensuring 1Hz trend charts render correctly for both `sleep_monitor` (flat) and `BM` (nested) devices.
- **Clinical Alert Path Migration**: Updated `processDoc` alert derivation logic to read from the new nested v2.0.0 paths (`bmDevice?.clinical?.news2?.total_score` and `bmDevice?.clinical?.fusion?.final_risk_level`), ensuring NEWS2 and Cardiac Risk alerts continue.

---

## Phase 8 Execution: Medical-Grade Waveform Canvas Engine & Clinical UX Rules
- **Hardware-Accelerated Renderer**: Created `MedicalWaveformRenderer` in `utils/medicalWaveformRenderer.js` utilizing HTML5 Canvas 2D and `requestAnimationFrame` for 60/120 FPS oscilloscope rendering.
- **Clinical UX Rule 1 (Strict Sweep Speed)**: The animation loop consumes samples at the exact native rate (e.g., 250Hz). If the browser lags, samples are dropped rather than applying a "catchup factor", ensuring the physical 25mm/s sweep speed remains perfectly calibrated for clinical interval measurement.
- **Clinical UX Rule 2 (Tab-Gated Rendering)**: The React wrapper explicitly calls `renderer.stop()` when the user switches away from the "BM" tab, preventing background CPU/GPU drain and battery depletion.
- **Clinical UX Rule 3 (Responsive Grid)**: Implemented a `ResizeObserver` in the React wrapper that triggers the renderer's `resize()` method, instantly recalculating the `pxPerMm` ratio and redrawing the 1mm/5mm medical grid without distorting the waveform.
- **Lead-Off Simulation**: Implemented `renderLeadOffFrame()` to draw a dashed gray flatline at the vertical midpoint and halt queue processing when hardware `lead_off` or `probe_off` flags are triggered.
- **Buffer Overflow Protection**: Capped the internal FIFO queue at 2 seconds of data. If the browser tab is backgrounded and data accumulates, the oldest samples are dropped to maintain a real-time visual representation upon focus.

---

## Phase 9 Execution: Waveform Panel Components & Tab Gating (Canvas Integration)
- **React/Canvas Decoupling**: Refactored `EcgWaveformPanel.jsx` and `Spo2PlethChart.jsx` to remove legacy `waveHistory` props. Components now accept `liveDoc` and extract waveform arrays directly from `liveDoc.devices.BM.waveforms`.
- **Lifecycle Management**: Integrated the Phase 8 `MedicalWaveformRenderer` class. The React components manage the renderer's lifecycle via `start()` and `stop()` methods, eliminating the need for React to track `requestAnimationFrame` IDs.
- **Tab-Gated CPU/GPU Savings**: Implemented strict `useEffect` hooks that call `renderer.stop()` when `activeTab !== "BM"`, ensuring zero background processing overhead when viewing the Non-Contact Sleep Monitor tab.
- **Responsive Medical Grids**: Attached a `ResizeObserver` to the canvas elements that triggers `renderer.resize()`, ensuring the 1mm/5mm clinical grid and sweep speed remain physically calibrated regardless of browser window or sidebar state.
- **Clinical Overlays**: Added absolute-positioned, animated warning badges ("⚠ ECG LEAD OFF" / "⚠ SPO2 PROBE OFF") that trigger when the hardware `lead_off` or `probe_off` flags are detected in the v2.0.0 payload.

---

## 4. Frontend Technology Stack

- **Core Framework**: React 19.0.0 (`react`, `react-dom`)
- **Routing**: React Router DOM 7.5.1 (`react-router-dom`)
- **Build Tooling & Bundling**: CRACO 7.1.0 (`@craco/craco`) overriding Create React App (`react-scripts` 5.0.1)
- **Styling**: Tailwind CSS 3.4.17 (`tailwindcss`), PostCSS (`postcss`), Autoprefixer, `tailwind-merge`, `clsx`, `tailwindcss-animate`
- **UI Components & Primitives**: Radix UI Primitives (`@radix-ui/react-*`), Lucide React icons (`lucide-react`)
- **Visualizations**: Recharts 3.6.0 (`recharts`)
- **Form Management & Validation**: React Hook Form 7.56.2 (`react-hook-form`), Zod 3.24.4 (`zod`), `@hookform/resolvers`
- **Real-Time Data**: Native browser `WebSocket` with fallback `fetch` polling
- **Notifications**: Sonner 2.0.3 (`sonner`)
- **Date Handling**: `date-fns` 3.6.0

---

## 5. Frontend Architecture & Provider Hierarchy

### Application Startup Flow
1. Browser loads `public/index.html` containing `<div id="root"></div>`.
2. `src/index.js` mounts `<React.StrictMode>` -> `<BrowserRouter>` -> `<AuthProvider>` -> `<App />`.
3. [`AuthContext.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/context/AuthContext.js) executes `verifySession()` on mount by issuing an authenticated `GET /api/auth/me` call using `authFetch`.
4. While loading, `loading: true` prevents prematurely triggering auth redirects.
5. Once `/api/auth/me` resolves, `user` state is set, rendering `<AppRouter />` inside [`App.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/App.js).

### Provider Tree
```
<React.StrictMode>
  <BrowserRouter>
    <AuthProvider>
      <App>
        <AppRouter />
        <Toaster />
      </App>
    </AuthProvider>
  </BrowserRouter>
</React.StrictMode>
```

---

## 6. Routing Architecture & Access Control

Routing is managed in [`App.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/App.js) using React Router v7 and guarded by [`ProtectedRoute.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/components/ProtectedRoute.js).

### Route Table

| Path | Component | Layout | Allowed Roles | Access Requirements |
| :--- | :--- | :--- | :--- | :--- |
| `/` | `LandingPage` | None | Public | Checks `/api/auth/check-admin` -> redirects `/register` if no admin exists, else `/login` |
| `/register` | `Register` | None | Public | Bootstrap initial Superadmin registration |
| `/login` | `NewLogin` | None | Public | Username/Password login & Password reset flow |
| `/oauth-login` | `Login` | None | Public | Google/OAuth login interface |
| `/unauthorized` | `Unauthorized` | None | Public | Displayed on permission rejection |
| `/home` | `RoleHome` | Admin | `superadmin`, `hospital_admin`, `staff` | Redirects to role default home path |
| `/hospitals` | `HospitalManagement` | `AdminLayout` | `superadmin` | Managed hospital list & creation |
| `/dashboard` | `Dashboard` | `AdminLayout` | `superadmin`, `hospital_admin`, `staff` | Telemetry overview & aggregate statistics |
| `/patients` | `PatientList` | `AdminLayout` | `superadmin`, `hospital_admin`, `staff` | Patient registry and search |
| `/users` | `UserManagement` | `AdminLayout` | `superadmin`, `hospital_admin` | Create and manage system users |
| `/monitor/:patientId` | `PatientMonitor` | `AdminLayout` | `superadmin`, `hospital_admin`, `staff` | Real-time live patient monitor |
| `/devices` | `Devices` | `AdminLayout` | `superadmin`, `hospital_admin`, `staff` | Hardware inventory and patient assignment |
| `/my-health` | `PatientMonitor` | `PatientLayout` | `patient` | Patient personal telemetry monitoring view |
| `*` | Catch-all | None | All | Redirects to `/home` if authenticated, else `/login` |

---

## 7. State Management Architecture

The application relies on three distinct state layers:

1. **Global Auth State (`AuthContext.js`)**:
   - **Owned State**: `user`, `token`, `loading`.
   - **Persistence**: `localStorage.getItem("session_token")`.
   - **Mutators**: `setUser`, `saveToken`, `logout`.

2. **Connection & Real-time Mode State (`useConnectionManager.js`)**:
   - Implemented as a Reducer state machine (`useReducer`):
     - Modes: `IDLE`, `CONNECTING`, `AUTHENTICATING`, `CONNECTED`, `STALE`, `RECONNECTING`, `POLLING`, `AUTH_FAILED`, `OFFLINE`.
   - **Refs**: Non-rendering transport references (`wsRef`, `pingIntervalRef`, `staleWatchdogRef`).

3. **Telemetry & Feature State (`useTelemetryProcessor.js`)**:
   - `liveDoc`: Last confirmed live telemetry packet (preserved even if connection goes offline).
   - `connectionDoc`: Latest incoming control or data frame (drives connection UI states).
   - `hrHistory`, `rrHistory`: Arrays of historical graph points capped at `CHART_MAX_POINTS` (default: 60).
   - `alertLog`: Cumulative list of active alerts capped at `ALERT_MAX_ENTRIES` (default: 50).

---

## 8. Real-Time Telemetry Pipeline & WebSocket Architecture

The real-time streaming pipeline is implemented in [`useConnectionManager.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/hooks/useConnectionManager.js).

### Data Flow & Connection Lifecycle
1. **URL Construction**: WebSockets connect to `ws://` (or `wss://`) `${BACKEND_URL}/api/ws?patient_id=${patientId}`.
2. **Authentication Frame**: Token is **NOT** passed in the URL. Upon `onopen`, the client sends an explicit auth payload: `{"type": "auth", "token": "<token>"}` within 5 seconds (`WS_AUTH_TIMEOUT_MS`).
3. **Handshake Verification**: Server returns `{"type": "auth_ok"}`. The client sets mode to `CONNECTED` and starts pinging.
4. **Heartbeat Protocol**: Client sends `{"type": "ping"}` every 25s (`WS_PING_INTERVAL_MS`). Must receive `{"type": "pong"}` within 35s (`WS_PONG_TIMEOUT_MS`), or the socket is closed.
5. **Staleness Watchdog**: Every 2s, client checks time since last packet. If >10s (`STALE_TIMEOUT_MS`), connection mode transitions to `STALE`.
6. **Reconnection & Fallback**: Retries up to 3 times (`WS_MAX_RETRIES`) using exponential backoff with random jitter. If retries fail, it falls back to HTTP polling `GET /api/dashboard-stream?patient_id=${patientId}` every 3s (`POLL_INTERVAL_MS`).
7. **Schema & Ordering Validation**: Every packet is validated via Zod ([`telemetrySchema.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/validation/telemetrySchema.js)). Discards packets where `epoch <= latestEpoch`.

```
[WebSocket Client] ---> ON_OPEN ---> SEND {type: "auth", token}
        |                                     |
        v                                     v
  Receive {type: "auth_ok"} <------- Server Validation
        +---> Start 25s Ping Timer
        +---> Process Telemetry Packets ---> Zod Validation ---> Update UI State
```

---

## 9. Recharts Visualization Architecture

Recharts is utilized in [`HrChartPanel.jsx`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/components/HrChartPanel.jsx) and [`RrChartPanel.jsx`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/components/RrChartPanel.jsx).

### Heart Rate Trend Chart (`HrChartPanel.jsx`)
- **Chart Type**: `<AreaChart>` with a vertical linear gradient fill (`#EF4444`).
- **Interactive Filtering**: Client-side filtering dropdown allowing timespan filtering (Last 5 min, 15 min, 30 min, 1 hr, 3 hr, 6 hr, 12 hr, 24 hr).
- **Y-Axis Range**: Domain hardcoded to `[40, 160]` BPM.
- **Optimization**: Wrapped in `React.memo` to prevent unnecessary re-renders when parent states change.

### Respiration Rate Trend Chart (`RrChartPanel.jsx`)
- **Chart Type**: `<AreaChart>` with a vertical blue gradient fill (`#3B82F6`).
- **Y-Axis Range**: Domain hardcoded to `[0, 30]` RPM.
- **Data Source**: Driven by `rrHistory` populated via `useTelemetryProcessor`.

---

## 10. Frontend-Backend Data Contracts & Field Translation

The frontend implements defensive field translation layers in [`VitalsGrid.jsx`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/components/VitalsGrid.jsx) and [`PatientMonitor.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/pages/PatientMonitor.js) to support multiple hardware telemetry schema formats:

| Frontend Concept | Primary Field | Fallback Field 1 | Fallback Field 2 |
| :--- | :--- | :--- | :--- |
| **Respiration Rate** | `liveDoc.br` | `liveDoc.rr` | `null` |
| **SpO2 (Blood Oxygen)** | `liveDoc.spo2` | `liveDoc.bh` | `null` |
| **Blood Pressure** | `liveDoc.bp` | `liveDoc.bb` | `null` |
| **Firmware Version** | `liveDoc.firmware` | `liveDoc.fw` | `""` |

### Alert Flags Handled
- `hh`: High Heart Rate
- `aa`: Apnea Alert
- `aw`: Unexpected Wakeup
- `bl`: Low Battery
- `high_load`: Device High Load
- `fl`: Fall Detected
- `bx`: Bed Exit
- `im`: Immobility Warning
- `dt`: Deterioration Trend
- `mp`: Multiple Persons Detected
- `di`: Sleep Disturbance

---

## 11. Custom Hooks Reference

### `usePermissions()`
- **File**: [`src/hooks/usePermissions.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/hooks/usePermissions.js)
- **Purpose**: Exposes role helper booleans (`isSuperAdmin`, `isHospitalAdmin`, `isStaff`, `isPatient`, `isAdmin`) and permission helpers (`can(permission)`, `canCreate(targetRole)`, `canAssignDevices`).

### `useConnectionManager(patientId)`
- **File**: [`src/features/patientMonitor/hooks/useConnectionManager.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/hooks/useConnectionManager.js)
- **Purpose**: Manages WebSocket lifecycle, authenticates session, handles ping/pong heartbeat, staleness detection, exponential retries, and HTTP polling fallback.
- **Returns**: `{ connState, doc, dispatch, manualRetry, onDocReceived }`.

### `useTelemetryProcessor()`
- **File**: [`src/features/patientMonitor/hooks/useTelemetryProcessor.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/features/patientMonitor/hooks/useTelemetryProcessor.js)
- **Purpose**: Accumulates chart history arrays (`hrHistory`, `rrHistory`), derives transition-based alerts into `alertLog`, and manages `liveDoc` vs `connectionDoc`.
- **Returns**: `{ liveDoc, connectionDoc, hrHistory, rrHistory, alertLog, lastUpdate, processDoc, initializeHistory }`.

---

## 12. API & Network Integration Layer

All API requests pass through [`authFetch.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/utils/authFetch.js), which automatically injects `Authorization: Bearer <session_token>` from `localStorage`.

### Main Frontend Endpoints Referenced
- `GET /api/auth/me`: Validates session and gets active user profile.
- `POST /api/auth/login`: Authenticates credentials and yields session token.
- `POST /api/auth/logout`: Invalidates session on server.
- `GET /api/auth/check-admin`: Determines system initialization status.
- `POST /api/auth/request-password-reset`: Requests password reset token.
- `POST /api/auth/reset-password`: Resets user password using reset token.
- `GET /api/patients/:patientId/telemetry-history`: Fetches historical telemetry records for initial chart population.
- `GET /api/dashboard-stream`: HTTP polling fallback for real-time telemetry.

---

## 13. Tailwind CSS & UI Architecture

Tailwind CSS v3 is configured in [`tailwind.config.js`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/tailwind.config.js).
- **CSS Variable Color Palette**: Uses `hsl(var(--primary))`, `hsl(var(--background))`, etc., defined in [`src/index.css`](file:///c:/olt-innovation-team-portal/health-check-up-monitoring-system/frontend/src/index.css).
- **Component Primitives**: Uses `class-variance-authority` (cva) and `tailwind-merge` (`cn()` helper in `src/lib/utils.js`) for dynamic variant resolution on Radix UI components.
- **Dark Mode**: Class-based dark mode (`darkMode: ["class"]`).

---

## 14. Change Impact Matrix for AI Coding Agents

| If Modifying Component / File | Impacted System | Files & Systems to Check |
| :--- | :--- | :--- |
| `src/context/AuthContext.js` | Session state, token storage | `utils/authFetch.js`, `components/ProtectedRoute.js`, `hooks/usePermissions.js` |
| `src/constants/roles.js` | Access rules, navigation | `hooks/usePermissions.js`, `components/Sidebar.js`, `App.js` routes |
| `useConnectionManager.js` | WebSocket / Polling | `PatientMonitor.js`, `useTelemetryProcessor.js`, backend `/api/ws` contract |
| `useTelemetryProcessor.js` | Charts, Alerts, History | `HrChartPanel.jsx`, `RrChartPanel.jsx`, `AlertPanel.jsx`, `VitalsGrid.jsx` |
| `telemetrySchema.js` | Telemetry validation | `useConnectionManager.js`, backend telemetry payload definition |
| `tailwind.config.js` / `index.css` | Global styling & dark mode | All `components/ui/*` primitives, `AdminLayout.js` |

---

## 15. Known Technical Debt & Risk Areas

1. **Dual Storage of Session Token**:
   - Session token is stored in both `AuthContext` state AND `localStorage`. `authFetch` reads directly from `localStorage.getItem("session_token")`. Ensure `saveToken()` is always used to modify token to prevent state mismatch.
2. **Missing Automated Unit Tests**:
   - No `.test.js` or `.spec.js` test suite files exist in `src/`. All validation relies on manual testing or backend E2E tests.
3. **Hardcoded Chart Domains**:
   - `HrChartPanel.jsx` has `domain={[40, 160]}` hardcoded. Extreme tachycardia (>160 BPM) or severe bradycardia (<40 BPM) will render out-of-bounds on the chart area unless domain is dynamically scaled.
4. **Backend URL Fallback Heuristics**:
   - `PatientMonitor.js` contains custom environment/hostname resolution logic (`resolveBackendUrl`) fallback to `:8000` on localhost. Relying on `REACT_APP_BACKEND_URL` is preferred.

---

## 16. Developer Workflow & Build Commands

- **Install Dependencies**: `yarn install` (or `npm install`)
- **Start Development Server**: `npm start` (Runs `craco start` on `http://localhost:3000`)
- **Build Production Bundle**: `npm run build` (Runs `craco build`, outputs to `build/`)
- **Run Tests**: `npm test` (Runs `craco test`)

---

## 17. Final Architecture Summary

The **VitalSync Frontend** is a well-structured, production-ready React 19 SPA built specifically for low-latency clinical monitoring. By delegating real-time connection management to a dedicated reducer-backed hook (`useConnectionManager`) and schema validation to Zod (`telemetrySchema`), it ensures high stability, smooth chart rendering via Recharts, and fallback resilience against network disruptions.

---

## 18. Phase 0 Addendum: Multi-Device Payload Compatibility Note

A future `devices.sleep_monitor` and `devices.BM` key will appear additively on WebSocket (`/api/ws`) and dashboard stream (`/api/dashboard-stream`) payloads once Phase 2/3 ship, with zero impact to current field reads. There will be zero visual or rendering regression on the patient monitor console for single-device patients, and no immediate frontend modifications are required to preserve existing functionality.

---

## 19. Phase 1 Execution Addendum: Multi-Device Query API Contract

- **API Note**: The `/api/patient/device` endpoint now returns a `devices` array containing all active device assignments for a patient, alongside the legacy `device` primary object. This allows frontend clients to query and map multiple active devices scoped by type.

---

## 20. Phase 2 Execution Addendum: Telemetry Stream Contracts & History APIs

- **Telemetry Stream Contracts**: WebSocket streams (`/api/ws`) and dashboard polling loops (`/api/dashboard-stream`) now emit resolved payloads with an additive `devices` object mapping device types to their respective resolved metrics (e.g. `devices.sleep_monitor`, `devices.BM`). Top-level compatibility fields mapping to the primary device (e.g. `sleep_monitor`) are preserved to prevent visual regressions.
- **History API Query Parameter**: `/api/patients/{id}/telemetry-history` and `/api/patients/{id}/chart-history` now support an optional `device_type` query parameter, enabling clients to filter historical vital metrics by hardware type.

---

## 21. Phase 3 Execution Addendum: Telemetry Stream Contracts

- **WebSocket Telemetry Stream Frame Structure**: WebSocket streams (`/api/ws`) now deliver all live telemetry frames and the initial connection snapshot wrapped in a standardized typed envelope: `{"type": "telemetry_update", "patient_id": "...", "timestamp": "...", ...resolved_metrics...}`. The nested `devices` mapping (under `devices.sleep_monitor` and `devices.BM`) is fully integrated inside this frame.
- **Polling Stream Exemption**: The HTTP GET `/api/dashboard-stream` REST polling route remains unwrapped (omitting the `"type"` header envelope wrapper) to support legacy polling behavior.

---

## 22. Phase 4 Execution: Frontend Transport & State Layer (Hooks)

- **`telemetrySchema.js`**: Extended Zod schemas to define strict sub-schemas `BerryDeviceSchema` (for the single-schema BM devices) and `SleepMonitorDeviceSchema` (for sleep monitor devices) under the optional `devices` key, ensuring that hardware payload fields (e.g. `devices.BM.hr`) are type-checked rather than silently passing via `z.any()`. Left all top-level flat fields unchanged for legacy fallback capability.
- **`useConnectionManager.js`**: Refactored the single-scalar `epoch <= latestEpoch` ordering guard to track epochs per-device-type using a new helper function `isFrameAdvancing(prevEpochs, frame)`. This resolves a critical regression where BM-only stream updates were discarded due to unchanged top-level epochs (sourced from sleep_monitor devices). Added frame-type filtering to only process WebSocket payloads explicitly typed `"telemetry_update"`, with unknown types ignored and logged.
- **`useTelemetryProcessor.js`**: Integrated `devices` passthrough on the `liveDoc` state. Added `ecgWaveHistory` and `spo2WaveHistory` circular buffers with a fixed cap of `WAVE_MAX_POINTS = 300` that populate only from active streaming batches (no history param backfill in this phase). Implemented transition-based clinical risk alerts for `news2_score` and `cardiac_risk_label` changes, logging transitions only on state changes.
- **BM-Only Patient Gotcha**: Explicitly documented that for BM-only patients, legacy flat fields (e.g. `liveDoc.hr`) remain falsy or undefined by design. Cross-population is avoided to prevent visual interference with Phase 5's dedicated BM card layouts.

---

## 23. Phase 5 Execution: Tab-Based Multi-Device Dashboard Architecture

- **`PatientMonitor.js`**: Refactored the dashboard routing and layouts to implement a Tab Bar when `isDual === true` (both sleep_monitor and BM assigned), allowing seamless switching between Non-Contact Sleep Monitor and Berry Wearable Monitor tabs. The Tab Bar is dynamically hidden when `isDual === false`. Applies identically across both clinical `/monitor/:patientId` and patient-facing `/my-health` views. Unconditionally hoisted all Hooks to the top level of the component, resolving early return React lifecycle violations.
- **`VitalsGrid.jsx`**: Refactored to support a strict data isolation model gated by `deviceType`. Gating isolates Non-Contact sleep staging, Bed Exit/Presence, Distance, and Room Environment under the sleep_monitor view, while isolating SpO2, Blood Pressure, Temp, NEWS2, and AI Rhythm analysis under the BM view.
- **`<EcgWaveformPanel />` & `<Spo2PlethChart />`**: Updated with an `activeTab` prop to return `null` when the active tab is not `"BM"`, preventing high-frequency waveform processing overhead on the sleep monitor view.
- **`Devices.js`**: Refactored the registration modal to select type via a select dropdown, and patient assignment modal to omit client-side type payloads (derived server-side) while displaying candidate device type labels and surfacing 409 database conflicts verbatim.
- **Aesthetic & Diagnostic Verification**: Prohibited colors (#3d1f2e or #1e1712) were strictly avoided. Dynamic tab visibility and strict data isolation have been verified via passing Jest tests.

---

## 24. Phase 5 Fixes: Defensive Formatting

- **VitalsGrid Defensive Formatting**: Fixed a `TypeError: distanceVal.toFixed is not a function` runtime crash caused by inconsistent telemetry payload types (e.g., `{di: false}` vs `{di: 0.46}`). Applied strict defensive guards (`!= null && typeof val !== "boolean" && !isNaN(Number(val))`) across all `.toFixed()` usages in `VitalsGrid.jsx` (specifically for distance, sleep quality, cardiac risk probability, heartbeat confidence, and breath confidence), ensuring graceful fallbacks.

## Phase 10 Execution: Tab-Scoped Metadata & Backend Collection Fix
- **Backend Collection Fix**: Corrected _resolve_berry_device in 	elemetry_service.py to query 	elemetry_db["berry-vitals"] (hyphen, not underscore) and sort by 	imestamps.epoch to align with the v2.0.0 schema and Phase 2 indexes. Explicitly nullifies timestamps in the source: "empty" return object to prevent legacy data leakage.
- **Frontend Scoped Timestamps**: Introduced ctiveLastTelemetry and hasActiveTelemetry memos in PatientMonitor.js to derive the "Last Telemetry" timestamp exclusively from the active tab's device object (ssignedDevices.BM or ssignedDevices.sleep_monitor). This prevents the sleep monitor's historical timestamp from bleeding into the Berry Wearable tab's status badge.
- **DeviceCard Isolation**: Updated DeviceCard props on the BM tab to read strictly from ssignedDevices.BM.device (e.g., attery_pct, hardware, irmware), completely decoupling it from root-level liveDoc legacy fields.
- **Empty State Gracefulness**: Verified that VitalsGrid.jsx defensive fallbacks (?? "") naturally handle source: "empty" payloads without crashing or displaying stale non-contact data.

## Phase 11 Execution: Scoped Footer Metadata & Empty State Clinical Badges
- **Footer Context Alignment**: Updated PatientMonitor.js to pass ctiveTelemetry-scoped isoTimestamp and eventId to FooterBar, preventing the footer from displaying stale sleep_monitor metadata when the "BM" tab is active.
- **Clinical Empty State Protection**: Refactored VitalsGrid.jsx to introduce a hasNews2Data guard. When 
ews2_score is missing or null, the UI now renders a neutral slate "Awaiting Data" badge and "Awaiting clinical data..." sublabel, eliminating false "Normal" clinical reassurance.
- **v2.0.0 Schema Alignment**: Updated NEWS2 and HRV data extraction in VitalsGrid.jsx to explicitly check nested v2.0.0 paths (	elemetry?.clinical?.news2?.total_score and 	elemetry?.clinical?.hrv?.label), ensuring accurate rendering of the new analytics payload structure.

## Phase 13 Execution: Schema Shock Absorber & Flattened BM UI Contract
- **In-Place Shock Absorber (useTelemetryProcessor.js)**: Implemented a defensive data normalizer in processDoc that flattens the strictly nested v2.0.0 BM telemetry into a flat, predictable dictionary for the React components. This decouples the UI from any future backend schema changes.
- **Waveform Accumulation**: Moved ecg_wave_batch and spo2_wave_batch extraction directly into processDoc, leveraging the flattened schema to correctly slice and populate ecgWaveHistory and spo2WaveHistory.
- **Analytics Delay Support**: The alert derivation loop now explicitly checks has_analytics before evaluating 
ews2_score or cardiac_risk_label, ensuring alerts are not suppressed or triggered prematurely during the 2-minute AI processing delay.
- **DeviceCard Hardware Metadata (DeviceCard.jsx)**: Added support for new metadata fields ( attery percentage instead of categorical state, and hardware version) specifically for Berry devices, with graceful fallbacks for legacy sleep monitors.

## Phase 15 Addendum: MongoDB Fallback & Canvas Safety Contract
**Status:** ✅ VERIFIED (Zero Frontend Code Changes Required)
**Context:** With the backend implementing Cache-Aside Rehydration and Waveform Safety Injection (Backend Phase 15), the frontend's existing Phase 13 Shock Absorber and Phase 5 Tab Isolation are fully protected against MongoDB fallback edge cases.

**Contract Guarantees Consumed by Frontend:**
1. `liveDoc.devices.BM` always exists (even if `source: "empty"`).
2. `liveDoc.devices.BM.waveforms.ecg` and `.spo2` always exist with `samples: []` and `lead_off: false` / `probe_off: false`, preventing `undefined` property access crashes in `EcgWaveformPanel.jsx`.
3. `liveDoc.devices.BM.ecg_wave_batch` and `spo2_wave_batch` always resolve to arrays (empty during fallback), allowing `useTelemetryProcessor.js` to safely execute circular buffer accumulation without `TypeError`.
4. `assignedDevices.BM.device` safely defaults to `{}`, allowing `DeviceCard.jsx` to gracefully render fallback UI for hardware/battery metadata.

**Architectural Rule:** Frontend components must continue to rely on optional chaining (`?.`) and nullish coalescing (`?? ""`) for all telemetry fields. The backend guarantees the *structure* exists, but defensive frontend coding remains the standard for handling missing *values*.

## Phase 17 Addendum: Live WebSocket Pipeline Restoration
**Status:** ✅ VERIFIED (Zero Frontend Code Changes Required)
**Context:** The Valkey Pub/Sub to WebSocket live streaming pipeline fix delivers real-time `telemetry_update` frames to active frontend clients without modifying frontend code.

**Key UI Behaviors Restored:**
1. **Live Status Badge**: UI transitions instantly from "Device Offline / 20m ago" to **"Live"** with current timestamp.
2. **Real-Time Vitals Stream**: Heart Rate, SpO2, Respiration Rate, Temperature, and Blood Pressure update continuously on the BM tab without manual page refreshes.
3. **Shock Absorber Seamlessness**: `useTelemetryProcessor.js` receives WebSocket frames and updates `liveDoc` state without schema mismatch or rendering glitches.

## Phase 17 Addendum: Frontend Epoch Guard Fix
**Target File:** `frontend/src/features/patientMonitor/hooks/useConnectionManager.js`
**Context:** During the Phase 17 WebSocket pipeline restoration, a strict epoch guard bug was discovered that caused the UI to remain stuck on "Live" or generically fallback to "Data Stale" when the backend pushed an `is_online: False` state transition.
**Fix Implemented:**
- The `isFrameAdvancing` helper logic was modified from strictly greater than (`>`) to greater than or equal to (`>=`).
- When a device goes offline, the backend evaluates the offline state and broadcasts an update with the *same* `epoch` as the last known telemetry packet.
- The `>` check previously discarded these status frames as duplicates. The `>=` check safely allows these status frames through, ensuring `connectionDoc` is updated, and the backend-derived `is_online: False` flag correctly updates the "Device Offline" badge.
- Chart deduplication remains safely handled downstream in `useTelemetryProcessor.js`.

## Phase 18 Root Cause Resolution: Additive Dual-Device Stream Acceptance & Tab Auto-Focus
- **Root Cause Verified:** useTelemetryProcessor.js dropped valid packets when root source was "empty", ignoring nested devices.BM live payloads. PatientMonitor.js failed to switch focus to the active Berry tab in dual-device configurations, leaving live waveforms unmounted.
- **Resolution Applied:** Updated processDoc() to inspect nested device sources (hasLiveDevice) and force lastUpdate timestamp progression. Enhanced tab synchronization useEffect() to auto-focus the active wearable device stream.

## Phase 19 Root Cause Resolution: Additive Dual-Device Stream Acceptance & Tab Auto-Focus
- **Root Cause Verified:** useTelemetryProcessor.js dropped valid packets when root source was "empty", ignoring nested devices.BM live payloads. PatientMonitor.js failed to switch focus to the active Berry tab in dual-device configurations, leaving live waveforms unmounted.
- **Resolution Applied:** Updated processDoc() to inspect nested device sources (hasLiveDevice) and force lastUpdate timestamp progression. Enhanced tab synchronization useEffect() to auto-focus the active wearable device stream.

## Phase 20: Tab Auto-Focus & Multi-Device Stream Processing
- **Root Cause Verified:** Dual-device patient views were stuck on the inactive sleep monitor tab, leaving the Berry Wearable Monitor unmounted. `useTelemetryProcessor.js` dropped valid frames when the root `source` was not `"live"`.
- **Resolution Applied:** Updated `processDoc()` to accept live frames whenever nested `devices.BM.source === "live"`. Enhanced tab synchronization `useEffect()` to automatically focus the Berry Wearable Monitor tab upon live telemetry arrival.

25. Phase 19 Verification: Zero Frontend Changes for Bifurcated Fallback
- **Context:** Backend bifurcated MongoDB storage into `berry-vitals` (scalars) and `berry-waveforms` (high-frequency samples) for cost optimization. The backend resolver now performs a 3-collection merge during fallback to reconstruct the unified schema.
- **Impact Assessment:** No frontend modifications were required. The backend's Schema Masking ensures that fallback payloads contain the identical `waveforms` object structure expected by `useTelemetryProcessor.js` (including `ecg.samples`, `spo2.samples`, `lead_off`, `probe_off`). The Zod validation in `telemetrySchema.js` passes without changes. The `liveDoc` preservation logic in `useTelemetryProcessor` (`if (newDoc.source !== "live" && newDoc.source !== "database") return;`) correctly handles the `source: "database"` fallback state.
- **Files Verified (No Changes):** `useConnectionManager.js`, `useTelemetryProcessor.js`, `telemetrySchema.js`, `PatientMonitor.js`, `VitalsGrid.jsx`.

## Phase 22 Execution: Historical Vitals Chart & Clinical Tooltip
- **Objective:** Visualize persistent `berry-vitals` data with medical-grade precision.
- **Implementation:** Created `HistoricalVitalsChart.jsx` featuring a custom `MedicalTooltip` that displays exact Date, Time, Timezone, and Epoch. Implemented Min-Max variance bands for downsampled data.
- **Design System:** Integrated standard clinical color mappings (HR: Red, SpO2: Blue, RR: Green, Temp: Amber) and normal range `<ReferenceArea>` shading.
- **Constraint Maintained:** Completely decoupled from the real-time `useTelemetryProcessor` state. Operates purely as an independent historical read-path.

## Phase 22 Verification: Real-Time Stream Stabilization (Zero Client-Side Regression)
- **Objective:** Verified live rendering of 1Hz telemetry updates for patient `user_288f5347b34c` following backend WebSocket 1006 remediation.
- **Transport Verification:** Confirmed `useConnectionManager.js` successfully transitions through `CONNECTING` -> `AUTHENTICATING` -> `CONNECTED` ("Live") upon receiving `auth_ok`.
- **State Machine Integrity:** Confirmed `useTelemetryProcessor.js` processes 1Hz `telemetry_update` frames without drops, updating `liveDoc`, vitals grids, and waveform histories.
- **Visual Validation:** Confirmed elimination of "Closed: code=1006" banner and verified active ECG/SpO2 oscilloscope sweeping in the DOM.

## Phase 24 Resolution: Zod Schema Tolerance for Null Timestamps (`iso_timestamp: null`)
- **Root Cause Identified**: `TelemetrySchema` strictly defined `iso_timestamp: z.string().optional()`. When offline or initial snapshot packets sent `iso_timestamp: null`, Zod threw `ZodError: Expected string, received null`, causing `useConnectionManager.js` to discard all incoming frames and freeze React state.
- **Fix Applied**: Updated `telemetrySchema.js` to define `iso_timestamp: z.string().nullable().optional()`, along with all vital and epoch fields.
- **Validation Outcome**: Verified in browser DevTools that incoming WebSocket fallback frames pass validation, populating `liveDoc` and rendering "Device Offline - Showing Last Known Vitals" with active historical vitals.

## Phase 28 Resolution: Frontend Non-Stop Reload Loop & Hook Order Stabilization
- **Root Cause Verified**: `PatientMonitor.js` needed stable one-way tab initialization while live device capability snapshots changed during streaming; hooks remain unconditional before all render guards.
- **Resolution Applied**: Added ref-guarded BM-first tab initialization, defensive bounded waveform accumulation, and tolerant nested waveform timing metadata in the telemetry schema.
- **Verification**: Valkey was confirmed on port 6380 and the backend listener on port 8002. After a clean reload and live 1 Hz BM frames, three consecutive 10-second gates showed `Live`, `Device Online`, changing vitals, and mounted `Live ECG Waveform [BM]` / `Live SpO2 Plethysmograph [BM]` panels with no new React or Zod errors.
- **Reload Follow-up**: Initial cached frames also contained nullable waveform metadata, so `batch_timestamp_ms`, `lead_off`, and `probe_off` are explicitly nullable. The reload path was re-tested during a continuous 1 Hz stream and recovered directly into the BM dashboard after a full window reload.
- **Final Reload Fix**: `useConnectionManager` now exposes the validated document through React state as well as its ref, guaranteeing a render even if the callback ref is not ready during the first WebSocket snapshot. A full reload followed by a 34-second pause rendered cached BM vitals and both waveform panels; when no new hardware frame arrived, the UI correctly changed to `Data Stale` without returning to the loading shell.




- Waveform runtime note (2026-11-15): the renderer is the sole consumer of the mutable waveform buffers; React effects do not drain samples. The live metadata is passed through per-channel configuration, and device freshness must be read from the metric-keyed `signal_quality.data_freshness` entries. The erase beam is localized to the newly traversed strip to avoid erasing valid trace ahead of the cursor.
- Continuity correction (2026-11-15): sequence discontinuities are logged but are no longer expanded into large synthetic NaN runs. A transport underrun now renders a connected baseline; only explicit invalid source samples, lead/probe-off, and stale state may interrupt waveform continuity. The renderer remains the sole buffer consumer.
- Waveform continuity implementation (2026-11-15): renderer mode transitions now draw a controlled connector rather than restarting the path at the same x-coordinate. Queue underruns render baseline samples, and the erase beam repaints the local baseline after restoring grid pixels. This prevents dark holes and isolated dashes during packet bursts.
- Display cleanup (2026-11-15): the erase beam clears and restores only grid pixels; it no longer paints the channel baseline across every erased strip. This prevents a persistent center horizontal line from appearing in ECG and SpO2 canvases while preserving waveform rendering.
- Center-line removal (2026-11-15): renderer underruns and explicit invalid intervals now advance the sweep without painting a synthetic baseline. This removes the persistent horizontal center line from both waveform canvases; valid samples continue to render normally and restart cleanly after an interruption.
- Visibility-resume lifecycle (2026-11-15): `MedicalWaveformRenderer` pauses RAF and sample consumption on `document.visibilitychange`, waits two layout frames before resuming, ignores hidden-time elapsed duration, preserves cursor ratio across real resizes, and retains only a short latest prebuffer to prevent compressed catch-up bursts. Components destroy listeners on unmount and only stop on tab deactivation.
- Canvas initialization fix (2026-11-15): `resize()` now distinguishes an uninitialized renderer layout from an unchanged layout. Previously the first measurement compared the DOM rectangle with itself and returned early, leaving canvases at the browser default 300×150 backing size and producing blank waveform panels. Initial measurement now always establishes DPR-scaled backing dimensions.
- Timing/integrity validation (2026-11-21): added `waveformTimingValidator.js` and wired it into `useTelemetryProcessor`. The frontend now classifies valid, invalid, missing, sequence-gap, and rate-mismatch packets; suppresses unreliable waveform samples; rejects duplicate/out-of-order sequences; and synchronizes renderer state/overlays with packet integrity. `WaveformRingBuffer.consumeInto()` now consumes oldest unread samples FIFO instead of skipping to the newest unread region.
