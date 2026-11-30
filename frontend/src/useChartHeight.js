import { useEffect, useState } from "react";

const isShortLandscape = () =>
  typeof window !== "undefined" &&
  window.matchMedia("(orientation: landscape) and (max-height: 500px)").matches;

// Returns h(base): the chart height to use. On short landscape screens (phones) charts are
// capped so a chart plus its title fits on screen; elsewhere the base height is kept.
export default function useChartHeight() {
  const [short, setShort] = useState(isShortLandscape);
  const [vh, setVh] = useState(() => (typeof window !== "undefined" ? window.innerHeight : 900));
  useEffect(() => {
    const onChange = () => {
      setShort(isShortLandscape());
      setVh(window.innerHeight);
    };
    window.addEventListener("resize", onChange);
    window.addEventListener("orientationchange", onChange);
    return () => {
      window.removeEventListener("resize", onChange);
      window.removeEventListener("orientationchange", onChange);
    };
  }, []);
  return (base) => (short ? Math.max(160, Math.min(base, vh - 120)) : base);
}
