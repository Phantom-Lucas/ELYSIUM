import { useEffect, useRef } from "react";
import { mountReferenceApp } from "./reference/controller";
export default function App() {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => mountReferenceApp(root.current!), []);
  return <div id="elysium-prototype" ref={root} />;
}
