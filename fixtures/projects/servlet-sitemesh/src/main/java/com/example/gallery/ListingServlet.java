package com.example.gallery;

import java.io.IOException;

import javax.servlet.ServletException;
import javax.servlet.http.HttpServlet;
import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

/** A page reached by a forward: the SiteMesh filter decorates what the JSP writes. */
public class ListingServlet extends HttpServlet {

    @Override
    protected void doGet(HttpServletRequest req, HttpServletResponse resp) throws ServletException, IOException {
        req.setAttribute("count", 3);
        req.getRequestDispatcher("/WEB-INF/jsp/listing.jsp").forward(req, resp);
    }
}
