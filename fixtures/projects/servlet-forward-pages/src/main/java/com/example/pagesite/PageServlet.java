package com.example.pagesite;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

import javax.servlet.ServletException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/**
 * Serves the pages under WEB-INF/pages in two ways: {@code /<name>.page} forwards to the JSP, {@code /source/<path>}
 * reads the JSP file through the servlet context and writes its text (a static preview; the JSP is not compiled).
 */
public class PageServlet extends HttpServlet {

    private static final String BASE = "/WEB-INF/pages";

    @Override
    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws ServletException, IOException {
        String servletPath = req.getServletPath();
        if (servletPath.endsWith(".page")) {
            String name = servletPath.substring(1, servletPath.length() - ".page".length());
            req.getRequestDispatcher(BASE + "/" + name + ".jsp").forward(req, resp);
            return;
        }
        String path = req.getPathInfo();
        if (path == null || !path.endsWith(".jsp")) {
            resp.sendError(HttpServletResponse.SC_NOT_FOUND);
            return;
        }
        String resourcePath = "/WEB-INF/pages" + path;
        if (getServletContext().getResource(resourcePath) == null) {
            resp.sendError(HttpServletResponse.SC_NOT_FOUND);
            return;
        }
        ByteArrayOutputStream buf = new ByteArrayOutputStream();
        try (InputStream in = getServletContext().getResourceAsStream("/WEB-INF/pages" + path)) {
            byte[] chunk = new byte[4096];
            int n;
            while ((n = in.read(chunk)) > 0) {
                buf.write(chunk, 0, n);
            }
        }
        resp.setContentType("text/plain;charset=UTF-8");
        resp.getWriter().write("SOURCE OF " + path + "\n" + new String(buf.toByteArray(), StandardCharsets.UTF_8));
    }
}
