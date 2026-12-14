package com.example.ledger.web;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.springframework.web.servlet.HandlerInterceptor;

/** Marks every page the dispatcher serves, so that a request shows the interceptor ran. */
public class AuthInterceptor implements HandlerInterceptor {

    public static final String HEADER = "X-Ledger-Auth";

    @Override
    public boolean preHandle(HttpServletRequest request, HttpServletResponse response, Object handler) {
        response.setHeader(HEADER, "checked");
        return true;
    }
}
