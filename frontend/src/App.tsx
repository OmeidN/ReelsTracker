import { useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";
import { api } from "./api";
import { StatusBar } from "./components/StatusBar";
import ContentDetail from "./pages/ContentDetail";
import ImportPage from "./pages/Import";
import Linking from "./pages/Linking";
import Overview from "./pages/Overview";

export default function App() {
  const [refreshKey, setRefreshKey] = useState(0);
  const [seed, setSeed] = useState(false);
  const bump = () => setRefreshKey((k) => k + 1);
  useEffect(() => {
    api.status().then((s) => setSeed(s.seed_data)).catch(() => {});
  }, [refreshKey]);

  return (
    <div className="app">
      <header className="topbar">
        <span className="brand">ReelsTracker</span>
        <nav className="nav">
          <NavLink to="/" end>Overview</NavLink>
          <NavLink to="/link">Link posts</NavLink>
          <NavLink to="/import">Import</NavLink>
        </nav>
        <StatusBar refreshKey={refreshKey} />
      </header>
      {seed && (
        <div className="banner">
          You're looking at seed (fake) data. Run <code>make reset-db</code> to start from an empty database
          before importing or syncing your own.
        </div>
      )}
      <Routes>
        <Route path="/" element={<Overview refreshKey={refreshKey} />} />
        <Route path="/content/:id" element={<ContentDetail onChange={bump} />} />
        <Route path="/link" element={<Linking onChange={bump} />} />
        <Route path="/import" element={<ImportPage onChange={bump} />} />
      </Routes>
    </div>
  );
}
