export const complaintPath = (id: string) => `/customer/complaints/${id}`

export const reportPath = (complaintId: string, reportId: string) =>
  `${complaintPath(complaintId)}/reports/${reportId}`
