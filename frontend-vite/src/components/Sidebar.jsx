import { NavLink } from "react-router-dom";

import favicon from "../assets/c3g_favicon.png";
import { useAuth } from "../context/useAuth.js";


function Sidebar() {
  const { isAdmin } = useAuth();

  function getNavLinkClass({ isActive }) {
    return isActive
      ? "sidebar-nav-link active"
      : "sidebar-nav-link";
  }

  return (
    <aside className="sidebar">
      <div>
        <a
          className="sidebar-brand"
          href="https://computationalgenomics.ca/"
          target="_blank"
          rel="noreferrer"
          aria-label="Canadian Centre for Computational Genomics website (opens in a new tab)"
        >
          <img
            src={favicon}
            alt="C3G favicon"
            className="sidebar-favicon"
          />

          <div className="sidebar-brand-text">
            <span className="brand-small">
              Canadian Centre for
            </span>

            <span className="brand-large">
              Computational
            </span>

            <span className="brand-large">
              Genomics
            </span>
          </div>
        </a>

        <div className="c3g-info">
          <p>
            Bioinformatics analysis, software development,
            and HPC services for life science research.
          </p>
        </div>

        <nav
          className="sidebar-navigation"
          aria-label="Main navigation"
        >
          <NavLink
            to="/toolkit"
            className={getNavLinkClass}
          >
            Validate / Generate
          </NavLink>

          {isAdmin && (
            <NavLink
              to="/database"
              className={getNavLinkClass}
            >
              Database Management
            </NavLink>
          )}

          {isAdmin && (
            <NavLink
              to="/users"
              className={getNavLinkClass}
            >
              Users
            </NavLink>
          )}

          {/* /docs is off unless API_DOCS_ENABLED=true (it skips OPA), so link it only in `npm run dev`. */}
          {import.meta.env.DEV && (
            <a
              className="sidebar-nav-link"
              href="/docs"
              target="_blank"
              rel="noreferrer"
            >
              API Docs
            </a>
          )}
        </nav>
      </div>
    </aside>
  );
}

export default Sidebar;