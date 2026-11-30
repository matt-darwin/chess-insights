import React, { useEffect, useState } from "react";
import App from "./App.jsx";
import DataPage from "./DataPage.jsx";

// Minimal hash routing: "#/data" shows the Data page, anything else the dashboard.
// Hash routes need no server-side rewrites (works with nginx try_files and Cloud Run as-is).
const currentRoute = () => (window.location.hash.startsWith("#/data") ? "data" : "dashboard");

export default function Root() {
  const [route, setRoute] = useState(currentRoute);

  useEffect(() => {
    const onHashChange = () => setRoute(currentRoute());
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  return route === "data" ? <DataPage /> : <App />;
}
