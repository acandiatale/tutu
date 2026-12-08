package com.example.shop.web;

import java.io.IOException;

import javax.servlet.Filter;
import javax.servlet.FilterChain;
import javax.servlet.FilterConfig;
import javax.servlet.ServletException;
import javax.servlet.ServletRequest;
import javax.servlet.ServletResponse;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/** Sends a request without a logged-in user to the login page (made-up example). */
public class LoginCheckFilter implements Filter {
    private String apiKey;

    public void init(FilterConfig config) {
        apiKey = config.getInitParameter("apiKey");
    }

    public void doFilter(ServletRequest req, ServletResponse res, FilterChain chain)
            throws IOException, ServletException {
        HttpServletRequest request = (HttpServletRequest) req;
        if (request.getSession(false) == null || request.getSession(false).getAttribute("user") == null) {
            ((HttpServletResponse) res).sendRedirect(request.getContextPath() + "/login.jsp");
            return;
        }
        chain.doFilter(req, res);
    }

    public void destroy() {
    }
}
