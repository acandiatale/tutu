package com.example.notice.web;

import javax.servlet.http.HttpServletRequest;

import org.apache.struts.action.ActionErrors;
import org.apache.struts.action.ActionForm;
import org.apache.struts.action.ActionMapping;
import org.apache.struts.action.ActionMessage;

/** The board a notice list is asked for. */
public class NoticeForm extends ActionForm {

    private String board;

    public String getBoard() {
        return board;
    }

    public void setBoard(String board) {
        this.board = board;
    }

    @Override
    public ActionErrors validate(ActionMapping mapping, HttpServletRequest request) {
        ActionErrors errors = new ActionErrors();
        if (board == null || board.trim().isEmpty()) {
            errors.add("board", new ActionMessage("error.board.required"));
        }
        return errors;
    }
}
