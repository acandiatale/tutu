package com.example.jspsite;

import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;

import javax.servlet.ServletException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/**
 * Mapped to *.jsp in web.xml: shows the text of /WEB-INF/pages/&lt;servlet path&gt; (a static preview; the page is
 * never compiled), and answers 404 itself when that file is missing.
 */
public class PreviewServlet extends HttpServlet {

    @Override
    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws ServletException, IOException {
        String path = req.getServletPath();
        String resourcePath = "/WEB-INF/pages" + path;
        if (getServletContext().getResource(resourcePath) == null) {
            resp.sendError(HttpServletResponse.SC_NOT_FOUND, "no page " + path);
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
        resp.getWriter().write("JSPSITE-PREVIEW " + path + "\n" + new String(buf.toByteArray(), StandardCharsets.UTF_8));
    }
}
