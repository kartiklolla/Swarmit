import { HashRouter, Route, Routes, useLocation } from "react-router-dom"
import { Toaster } from "@/components/ui/sonner"
import { TooltipProvider } from "@/components/ui/tooltip"
import Bazaar from "@/pages/Bazaar"
import Entry from "@/pages/Entry"
import Report from "@/pages/Report"

function RouteToaster() {
  const { pathname } = useLocation()
  const dark = pathname.startsWith("/bazaar") || pathname.startsWith("/report")
  return (
    <div className={dark ? "dark" : undefined}>
      <Toaster position="bottom-right" theme={dark ? "dark" : "light"} />
    </div>
  )
}

export default function App() {
  return (
    <HashRouter>
      <TooltipProvider delay={120}>
        <Routes>
          <Route path="/" element={<Entry />} />
          <Route path="/bazaar" element={<Bazaar />} />
          <Route path="/bazaar/:id" element={<Bazaar />} />
          <Route path="/report/:id" element={<Report />} />
          <Route path="*" element={<Entry />} />
        </Routes>
        <RouteToaster />
      </TooltipProvider>
    </HashRouter>
  )
}
