package com.example.shop.web;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;
import org.springframework.web.servlet.HandlerInterceptor;

/** C8: Spring MVC interceptor (javax.servlet types), registered in the dispatcher XML. */
public class AuditInterceptor implements HandlerInterceptor {
    private int seen;

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        seen++;
        response.setHeader("X-Audit", String.valueOf(seen));
        return true;
    }

    public int getSeen() {
        return seen;
    }
}
