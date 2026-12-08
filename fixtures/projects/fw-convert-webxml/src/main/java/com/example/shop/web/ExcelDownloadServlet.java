package com.example.shop.web;

import java.io.IOException;

import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/** Writes the order list as a spreadsheet (made-up example). */
public class ExcelDownloadServlet extends HttpServlet {
    protected void doGet(HttpServletRequest req, HttpServletResponse res) throws IOException {
        res.setContentType("application/vnd.ms-excel");
        res.getWriter().write("ORDER_ID\tAMOUNT\n");
    }
}
