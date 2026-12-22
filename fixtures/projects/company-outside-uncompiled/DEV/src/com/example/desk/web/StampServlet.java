package com.example.desk.web;

import java.io.IOException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import com.example.desk.util.Texts;
import com.example.stamp.Stamp;

public class StampServlet extends HttpServlet {
    @Override
    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws IOException {
        resp.setContentType("text/plain;charset=UTF-8");
        resp.getWriter().write(Stamp.seal(Texts.nvl(req.getParameter("text"), "desk")));
    }
}
