import { createServerClient } from '@supabase/ssr';
import { NextResponse, type NextRequest } from 'next/server';

export async function updateSession(request: NextRequest) {
  let supabaseResponse = NextResponse.next({
    request,
  });

  const pathname = request.nextUrl.pathname;
  const isLoginPage = pathname === '/login';
  const isAuthCallback = pathname.startsWith('/auth/callback');
  const isApiRoute = pathname.startsWith('/api/');
  const isAdminRoute = pathname.startsWith('/admin');
  const isStaticAsset = pathname === '/manifest.json' || pathname === '/favicon.ico' || pathname.startsWith('/icons/');

  // 백엔드 API 라우트(/api/)는 FastAPI가 인증을 처리하고,
  // 관리자 페이지(/admin)는 관리자 시크릿으로 인증하며,
  // PWA manifest.json 및 정적 리소스는 Supabase 조회 없이 즉시 통과
  if (isApiRoute || isAdminRoute || isStaticAsset) {
    return supabaseResponse;
  }

  const supabaseUrl = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const supabaseAnonKey = process.env.NEXT_PUBLIC_SUPABASE_ANON_KEY;

  // If Supabase credentials are missing or explicitly disabled, bypass authentication
  if (!supabaseUrl || !supabaseAnonKey || process.env.DISABLE_AUTH === 'true') {
    return supabaseResponse;
  }

  const supabase = createServerClient(supabaseUrl, supabaseAnonKey, {
    cookies: {
      getAll() {
        return request.cookies.getAll();
      },
      setAll(cookiesToSet) {
        cookiesToSet.forEach(({ name, value }) =>
          request.cookies.set(name, value)
        );
        supabaseResponse = NextResponse.next({
          request,
        });
        cookiesToSet.forEach(({ name, value, options }) =>
          supabaseResponse.cookies.set(name, value, options)
        );
      },
    },
    global: {
      fetch: (input, init) => {
        const controller = new AbortController();
        const timer = setTimeout(() => controller.abort(), 4000);
        return fetch(input, { ...init, signal: controller.signal }).finally(() =>
          clearTimeout(timer)
        );
      },
    },
  });

  // IMPORTANT: Do not run code between createServerClient and
  // supabase.auth.getUser(). Wrap with a hard timeout so slow/stale Supabase
  // calls never trigger Vercel 504 MIDDLEWARE_INVOCATION_TIMEOUT.
  let user = null;
  let timeoutId: ReturnType<typeof setTimeout> | undefined;
  try {
    const authResult = await Promise.race([
      supabase.auth.getUser(),
      new Promise<null>((resolve) => {
        timeoutId = setTimeout(() => resolve(null), 4500);
      }),
    ]);
    if (authResult && !authResult.error && authResult.data?.user) {
      user = authResult.data.user;
    }
  } catch (err) {
    console.error('Failed to get Supabase user in middleware:', err);
  } finally {
    if (timeoutId !== undefined) {
      clearTimeout(timeoutId);
    }
  }

  // If user is NOT logged in and not accessing public/login pages
  if (!user && !isLoginPage && !isAuthCallback) {
    const url = request.nextUrl.clone();
    url.pathname = '/login';
    if (pathname !== '/') {
      url.searchParams.set('redirectTo', pathname);
    }
    return NextResponse.redirect(url);
  }

  // If user IS logged in and trying to access /login, redirect to /
  if (user && isLoginPage) {
    const redirectTo = request.nextUrl.searchParams.get('redirectTo') || '/';
    const url = request.nextUrl.clone();
    url.pathname = redirectTo;
    url.searchParams.delete('redirectTo');
    return NextResponse.redirect(url);
  }

  return supabaseResponse;
}
