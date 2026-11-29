package com.example.stock.web;

import java.io.IOException;

import javax.servlet.http.HttpServletRequest;
import javax.servlet.http.HttpServletResponse;

import org.springframework.web.servlet.ModelAndView;
import org.springframework.web.servlet.mvc.Controller;

import com.example.stock.core.StockCatalog;

/** The project's own controller behind the report dispatcher (*.do). */
public class StockReportController implements Controller {

    private String title = "report";
    private StockCatalog catalog;
    private StockCatalog units;
    private StockCatalog profile;

    @Override
    public ModelAndView handleRequest(HttpServletRequest request, HttpServletResponse response) throws IOException {
        response.setContentType("text/plain;charset=UTF-8");
        response.getWriter().write(title + ": " + request.getServletPath()
                + "; catalog=" + (catalog == null ? "-" : catalog.getName())
                + "; units=" + (units == null ? "-" : units.getName())
                + "; profile=" + (profile == null ? "-" : profile.getName()));
        return null;
    }

    public String getTitle() {
        return title;
    }

    public void setTitle(String title) {
        this.title = title;
    }

    public StockCatalog getCatalog() {
        return catalog;
    }

    public void setCatalog(StockCatalog catalog) {
        this.catalog = catalog;
    }

    public StockCatalog getUnits() {
        return units;
    }

    public void setUnits(StockCatalog units) {
        this.units = units;
    }

    public StockCatalog getProfile() {
        return profile;
    }

    public void setProfile(StockCatalog profile) {
        this.profile = profile;
    }
}
