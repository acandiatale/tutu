package com.example.library.web;

import java.io.IOException;

import javax.servlet.ServletException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.springframework.web.context.WebApplicationContext;
import org.springframework.web.context.support.WebApplicationContextUtils;

import com.example.library.service.BookService;

/** The project's one servlet: answers with the description of one book from the root context's catalog service. */
public class CatalogServlet extends HttpServlet {

    private static final long serialVersionUID = 1L;

    @Override
    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws ServletException, IOException {
        WebApplicationContext ctx = WebApplicationContextUtils.getRequiredWebApplicationContext(getServletContext());
        BookService service = ctx.getBean("catalogService", BookService.class);
        resp.setContentType("text/plain;charset=UTF-8");
        resp.getWriter().write(service.describe("9780000000001"));
    }
}
