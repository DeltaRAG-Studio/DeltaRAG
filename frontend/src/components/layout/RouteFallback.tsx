import { useLocation } from "react-router-dom";
import { AuthBootSkeleton, PageSkeleton } from "@/components/ui/Skeleton";
import { LoginSkeleton } from "@/components/ui/LoginSkeleton";

/** Suspense placeholder for a pathname. `/` and `/login` use the sign-in skeleton. */
export function routeSkeletonKind(pathname: string): "login" | "page" | "workspace" {
  if (pathname === "/" || pathname === "/login") return "login";
  const publicPaths = ["/401", "/403", "/404", "/500"];
  const isPublic =
    publicPaths.includes(pathname) ||
    pathname.startsWith("/legal/") ||
    pathname.startsWith("/share/");
  return isPublic ? "page" : "workspace";
}

export function RouteFallback() {
  const { pathname } = useLocation();
  const kind = routeSkeletonKind(pathname);
  if (kind === "login") return <LoginSkeleton />;
  if (kind === "page") return <PageSkeleton />;
  return <AuthBootSkeleton />;
}
