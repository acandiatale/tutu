package com.example.shop.web;

import java.io.IOException;

import javax.servlet.DispatcherType;
import javax.servlet.RequestDispatcher;
import javax.servlet.ServletException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/**
 * Takes every *.jsp address of the shop. A browser asking for a .jsp gets a short notice with the marker
 * JSP-FRONT (pages are never opened directly); a forward from a controller goes on to the container's JSP
 * servlet, which is registered under the name "jsp".
 */
public class JspFrontServlet extends HttpServlet {

    public static final String MARKER = "JSP-FRONT";

    @Override
    protected void service(HttpServletRequest request, HttpServletResponse response)
            throws ServletException, IOException {
        if (request.getDispatcherType() != DispatcherType.REQUEST) {
            RequestDispatcher jsp = getServletContext().getNamedDispatcher("jsp");
            if (jsp == null) {
                response.sendError(HttpServletResponse.SC_INTERNAL_SERVER_ERROR, "no JSP servlet");
                return;
            }
            jsp.forward(request, response);
            return;
        }
        response.setContentType("text/plain;charset=UTF-8");
        response.getWriter().write(MARKER + " " + request.getServletPath());
    }
}
