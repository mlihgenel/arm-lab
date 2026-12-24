// Every component on one page, only with `npm run dev`: http://127.0.0.1:5173/#/dev/gallery
import { Play, Square } from "lucide-react";
import { useState } from "react";
import { EstopButton } from "../../shell/EstopButton";
import { StageLayout } from "../../shell/StageLayout";
import { setTheme, useTheme } from "../../state/theme";
import { Button, CheckList, Dialog, EmptyState, Field, Menu, NumberField, Panel, Progress, Segmented, StatusDot, Toast } from "../../ui";

const nothing = () => {};
export default function Gallery() {
  const [open, setOpen] = useState(false);
  const [rate, setRate] = useState<number | null>(30);
  const row = { display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center" } as const;
  return (
    <div style={{ display: "grid", gap: 24, padding: 24 }}>
      <div style={row}><h1>Component gallery</h1>
        <Segmented label="Theme" value={useTheme()} onChange={setTheme} options={[{ value: "auto", label: "System" }, { value: "light", label: "Light" }, { value: "dark", label: "Dark" }]} />
        <EstopButton /></div>
      <div style={row}>
        <Button variant="primary" size="l" icon={Play}>Start teleop</Button><Button icon={Square}>Stop</Button>
        <Button variant="quiet">Quiet</Button><Button variant="danger">Delete</Button><Button busy>Busy</Button>
        <Button size="s" why="Connect the arm first.">Record</Button>
        <Menu label="You have control" items={[{ label: "Release control", run: nothing }]} />
        <Button onClick={() => setOpen(true)}>Dialog</Button></div>
      <div style={row}><StatusDot tone="ok" label="Connected" /><StatusDot tone="warn" label="Parking" /><StatusDot tone="stop" label="Error" /><StatusDot tone="off" label="Not connected" /></div>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(280px, 1fr))", gap: 16 }}>
        <Panel title="Ready" collapsible><CheckList items={[{ key: "a", ok: true, label: "Leader arm" }, { key: "b", ok: false, label: "Wrist camera", hint: "No picture for 3 s.", fix: { label: "Reopen", run: nothing } }]} /></Panel>
        <Panel title="Fields"><Field label="Dataset name" hint="Letters, digits and dashes." error="This name is already used."><input defaultValue="cube-to-bin" /></Field>
          <NumberField label="Recording rate" value={rate} min={1} max={60} unit="Hz" onChange={setRate} /></Panel>
        <Panel title="Progress"><Progress label="Copying" value={0.42} /><Progress label="Looking for cameras" value={null} /></Panel>
        <EmptyState title="No datasets yet" text="Record your first one." action={<Button>Record</Button>} />
      </div>
      <Toast tone="ok" sticky text="Dataset saved." onDismiss={nothing} /><Toast tone="stop" sticky text="The arm did not stop." onDismiss={nothing} />
      <div style={{ position: "relative", minHeight: 520, overflow: "hidden", borderRadius: 16 }}>
        <StageLayout panel={<Panel tone="glass" title="Joints">Values</Panel>} cameras={["Front", "Wrist"].map((name) => <div key={name} style={{ flex: "none", width: 196, height: 147, borderRadius: 14, background: "var(--inset)" }}>{name}</div>)}
          dock={<><Button variant="primary" size="l">Start teleop</Button><Button size="l">Stop</Button></>}>{null}</StageLayout>
      </div>
      {open && <Dialog title="Go to rest position?" onClose={() => setOpen(false)} actions={<Button variant="primary" onClick={() => setOpen(false)}>Go to rest</Button>}>The arm moves slowly.</Dialog>}
    </div>
  );
}
