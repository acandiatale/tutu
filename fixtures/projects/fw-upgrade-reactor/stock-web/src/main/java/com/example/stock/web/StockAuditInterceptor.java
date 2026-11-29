package com.example.stock.web;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.springframework.web.servlet.HandlerInterceptor;

/** Marks the answers of the report dispatcher (registered in report-servlet.xml's mvc:interceptors). */
public class StockAuditInterceptor implements HandlerInterceptor {

    public static final String HEADER = "X-Stock-Interceptor";

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        response.setHeader(HEADER, "report");
        return true;
    }
}
